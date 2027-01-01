# e3MIS — field monitoring MIS (Django 5.2 + PostGIS)

Management information system for a community-development programme (admin-unit data is Benin:
Department → Commune → Arrondissement). UI is French by default (`LANGUAGE_CODE='fr'`, `en` too).

Two kinds of user (`authorization.CustomUser`, logs in by **email**, no username):

- **Staff / admins** (`is_field_agent=False`): AdminLTE desktop UI. Design forms, manage
  administrative units, agents and groups, view, edit and export submissions.
- **Field agents / facilitators** (`is_field_agent=True`): mobile web views under `…/mobile/`.
  Register trackable objects and fill in follow-up events. Login redirects to
  `/trackable-objects/mobile`; non-agents are sent on to the subprojects list.

## Branches

Two lines of work run in parallel (lead developer's decision, 31 Dec 2026), so the field launch is
not disturbed by new development:

| Line | Branch | What goes there | Server |
|---|---|---|---|
| **Launch** | `develop` | Bug fixes and improvements for the application in the field. The team's work lands here too. Production is deployed from it by the PIU team (through `mis-monitoring-prod`). | Demo: e3mis-demo. Production: government server |
| **CDD** | `feature/cdd` | The CDD cycle module (eDCC) and everything that depends on it. | Its own demo: https://e3mis-cdd-demo.vercel.app (never e3mis-demo) |

Rules:
- A fix for something that exists in the field goes to `develop` first, never straight to
  `feature/cdd`.
- After every push to `develop`, merge `develop` into `feature/cdd` (never the other way), run the
  tests there and push. CDD must always contain every fix of `develop`.
- `feature/cdd` is **not** merged into `develop` and not deployed to e3mis-demo or production until
  the lead developer says so.
- New migrations on both lines can clash: after merging `develop` into `feature/cdd`, run
  `makemigrations --check`; if two migrations share a number, add a merge migration on `feature/cdd`
  (never rename one that already ran on a server).
- The app and the dashboard follow the same pattern when CDD screens start: `main` = launch,
  `feature/cdd` = CDD, with `main` merged into `feature/cdd` after every push.

**CDD demo server** (created 1 Jan 2027): Vercel project `e3mis-cdd-demo`, its own private Blob store
(`e3mis-cdd-demo-files`) and its own database `e3mis_cdd` (a second database in the demo's Neon
project, copied from the demo that day; same users and passwords; CDD module switched on). It is
deployed from a second working folder, `../e3MIS-cdd` (a git worktree on `feature/cdd`, linked to
that Vercel project): `vercel deploy --prod` there can only reach the CDD demo, and in `e3MIS/` only
e3mis-demo. Migrate it like the demo, with that project's `DATABASE_URL_UNPOOLED`. Its data is not
kept in step with the demo's.

`feature/field-monitoring` is the finished merge branch (equal to an older `develop`; not used for
new work). `mis-monitoring-prod` = production branch (`develop` merged in by the PIU team).
`prod_config` is the older production setup; do not merge it back into `develop`. `main` is stale
(July 2025).

## Field monitoring (`fieldmonitoring/`)

Worksite visit verification, moved in from `suivi-terrain-backend` (Phase 1 of `../MERGE_PLAN.md`).
Apps: `core` (ProgrammeConfig, jobs, storage, geography), `registry` (worksites), `visits`
(check-in/out, photos, state machine), `review`, `compliance` (rules BR-1…BR-15), `warning`.
`fieldmonitoring/accounts/` is not an app: permissions, serializers and sign-in views for the API.
Tests in `tests/fieldmonitoring/`, named after rule IDs. The spec is `../spec/` in the workspace.

Its API is `/api/v1/…` **outside** the language prefix (docs `/api/docs/`), used by the Expo field
app and the React supervision dashboard. The MIS read-only API stays at `/fr/api/v1/…`.

Non-negotiables (from the spec; they govern visits, not MIS forms):
1. A failed check is never automatically `missed`: it is `unverified` and goes to a human. Every
   state change goes through `fieldmonitoring/visits/state_machine.py` (`apply()`), and a DB
   constraint enforces it.
2. Server time only; never store or compare device time. Visits recorded offline are dated by the
   trusted clock (`fieldmonitoring/core/trusted_clock.py`): a server-signed anchor from `/health/`
   plus the phone's monotonic uptime, never its wall clock. Anything unprovable keeps the receipt
   time and goes to review (`time_unproven`). `Visit.check{in,out}_time_source` records which.
3. The worksite is the unit; villages are labels.
4. Check-out is mandatory.
5. The tool warns, it does not enforce: no acknowledgement, escalation or action tracking.
6. Paused people are excluded from evaluation but always counted and shown.

Who sees what in supervision (`fieldmonitoring/accounts/permissions.py`, Dec 2026):
`supervised_users(viewer)` is the one rule: an SC sees their team, a regional specialist (the
**departmental level**) the FT/FC/SC whose commune lies in their région, national specialist / RdP /
admin everyone. `SeesSupervision` opens team presence, profiles, the review queue and the weekly
warning to all of them. **BR-10 amended:** the regional specialist may also resolve unverified
visits and confirm positions in their région (a take-over when the SC is absent: no timer, nothing
reassigned); the national level reads only. Pauses stay with SC / RdP / admin.
**Phone identifier:** check-in accepts `device_id`; `visits/services._check_device` raises the
flags `device_changed` / `device_shared` (30 days). Information only: they never change a state.

How it maps onto the MIS:
- **Users:** `CustomUser.role` (ft, fc, sc, regional/national specialist, rdp, admin), `supervisor`,
  `commune`, `region`. Roles drive visit rules; groups still decide which forms a user sees. Saving
  a user with a visiting role sets `is_field_agent`. `authorization.models.User` is an alias.
  On the MIS field-agents page a user gets a role and **administrative units of any level, as many
  as needed** (3 Nov 2026: an FT/FC has ~10 villages, sometimes in two communes; an SC may add a
  second commune for an interim). `authorization/hierarchy.py` derives the main commune/region (the
  one most units lie in; ties: current, else first added) and the
  supervisor (the commune's SC; picked only when there are several; none while the commune has
  no SC, and a new SC takes them over). A group's default role (`GroupRole`) fills an empty role.
  `manage.py backfill_user_scope [--apply]` aligns older users.
- **Geography:** the AdministrativeUnit tree. `ProgrammeConfig.region_level/commune_level/
  village_level` (Django admin or `manage.py set_programme_levels`; the agents page warns while
  unset) say which levels play those roles; unset, the tree position is used
  (`fieldmonitoring/core/geography.py`). Worksites derive `commune`/`region` from `village`.
- **Sign-in:** `POST /api/v1/auth/token/` with `email` (or `username`, which old app builds send;
  exact match). User ids are **strings** in this API (clients compare them with URL params).
- DRF answers 401 (with WWW-Authenticate) when signed out or expired; the apps refresh only on 401.
- CSV exports read `?format=csv` themselves (`IgnoreFormatParamNegotiation`); DRF's global format
  override stays on for drf-yasg.
- Keep old app builds working: accept old field names until those builds are gone
  (`grievance_raised` is still accepted as `issue_reported`).

## Forms API for the field app (`trackableobjects/field_api/`)

Offline-first API the Expo app uses for MIS forms (Phase 2 of `../MERGE_PLAN.md`), at
`/api/v1/forms/` (field agents only):
- `GET sync/?since=<iso>`: templates, follow-up events (with `depends_on`, `standalone`,
  `can_create`/`can_fill`), administrative units for pickers, `trackable_object_options`, changed
  records/responses, and the full `record_ids`/`response_ids` so the phone drops what it can't see.
- `POST push/`: `{items: [...]}` (≤100), applied in order, one result each: `created`, `updated`,
  `duplicate` (replay), `conflict` (`stale` edit or one-off `already_answered`, with the server copy),
  `invalid` (per-field `errors`), `forbidden`, `not_found`. Creates carry `client_uuid`; updates carry
  `base_version`. A response can point at a record created in the same batch (`record_client_uuid`).
- `POST attachments/` (multipart, idempotent by `client_uuid`) after the answers carry the
  `"Attachment"` marker; `GET attachments/<id>/` streams it after a permission check.

Rules: `trackableobjects/visibility.py` is the single source of who sees and fills what; the MIS
mobile screens use it too. Answers are re-checked with the MIS parser
(`field_api/validation.py`): every page, fields hidden by display conditions dropped, files via the
marker. Unknown answer keys are dropped. `manage.py seed_demo_forms` adds sample forms (idempotent).

Record lifecycle (`trackableobjects/lifecycle.py`, mirrored in the app's `src/lib/forms/lifecycle.ts`):
`TrackableObject.stages` lists stages, `FollowUpEvent.stages` where an event is open and
`stage_rules` how an answer moves the record (`RecordStageChange` keeps the history; MIS staff
"Reopen" on the record page). Push never rejects an answer for its stage (offline answers arrive
late); a rule only moves the record when the event was open in its stage. `creates_worksite`
records become a visits worksite (village = first administrative-level answer, GPS = pending
`ProvisionalCoordinate`, confirmed by an admin or the communal supervisor). `manage.py
seed_suivi_chantier` creates the COSO sub-project forms (F1 identification, F2 inspection, F3
provisional handover, F4 post-handover). Village zone (`AdministrativeUnit.zone`, `manage.py
import_village_zones`) sets the radius: `ProgrammeConfig.urban_tolerance_m` / `rural_tolerance_m`.
Population by sex (`AdministrativeUnit.population_male` / `population_female`, editable on the MIS
unit page, `manage.py import_unit_population`, sent to the app in forms sync) feeds F2's
beneficiary questions 2.3.7/2.3.8.

Field-app form engine extensions (COSO workbook of 4 Dec 2026; documented at the top of
`field_api/validation.py`, mirrored in the app's `src/lib/forms/schema.ts` + `context.ts`):
conditions and `min_field` may name `previous:<field>` (latest earlier answer among the record's
follow-ups, `trackableobjects/form_context.py`), `unit:<attr>` (the record's village) or
`record:<field>`; operators `is_empty` / `not_empty` / `is_not`; `ref` compares with another answer;
`options.auto` (server sets the answer), `options.choices_by` (choices filtered by an earlier
answer), `options.warnings` (app only), validators `exclusive` and `total_with`/`total_min`.
**Forms using them need app build ≥ 25**: older builds hide those questions and the server then
rejects the answers as incomplete. Reseed production only after build 25 is on the phones.

Visit forms (`trackableobjects/visit_forms.py`): records and responses carry `visit_key` (the
check-in idempotency key) and a `visit` link set by whichever of form or check-in reaches the
server second. A form 1 pushed with `worksite_id` completes the visited site instead of creating
one. Forms may use `validators.min_field` (a date/number not before another answer; checked in
`field_api/validation.py` and the app). Sync units carry `zone` and `radius_m`. The app requires one
form per visit on sub-project sites; `check_out` with
`form_missing_note` sends the visit to review (`UnverifiedReason.FORM_MISSING`, the note becomes
the field reason).

Sub-project sites and positions (field tests, Oct 2026):
- Form 1's village field has `min_admin_level_order` = `max_admin_level_order` = the village level:
  a region or commune fails validation (`utils/json_form_parser.py`, same rule in the app picker).
  It is also `administrative_level_restriction` ("my units", migration 0024): agents get their
  units' villages (`visibility.own_units`, falling back to their commune); MIS staff without units
  are unrestricted (`staff_unit_ids` returns None).
- Editing form 1 (`lifecycle.on_record_updated`) renames the site and, if the village changed,
  moves it to that village/commune (radius follows the zone until a position is confirmed).
- `registry/views.coordinate_scope(user)`: admin = all sites; SC = sites in their commune or
  created by their team. It drives the Coordinates queue, confirm/reject, and
  `pending_position_sites()` (the "Positions à confirmer" counts on `team/presence/` and in the
  weekly warning's `activity` block: check-ins, verified, new sites, pending positions — information
  only, DEC-6). An SC who may confirm a pending capture also sees that visit's photo
  (`visits/views._confirms_capture_of`).
- Nearby list: sites without a confirmed position are listed when in a nearby village, when their
  pending capture is within the radius, or when assigned to the agent.

## Data management and MIS dashboard (`datahub/`)

Brice's request of 20 Nov 2026. Pages under `/fr/data/` (namespace `datahub`): `dashboard`
(`/data/`), `table_list` (`/data/tables/`), `table` (`/data/tables/<slug>/`), `table_export`
(`…/export/csv|xlsx/`). Slugs: `record-<TrackableObject id>`, `response-<FollowUpEvent id>`,
`check-ins`, `validations` (supervisor decisions, from `VisitEvent`), `positions`
(`ProvisionalCoordinate`), `edits` (corrections), `deletions`.

- `datahub/tables.py`: one class per table; `columns()` and `rows()` feed both the page and the
  download, so they always match. Every table has the row ID, the **site ID** (worksite uuid) and
  the sub-project ID (`TO-…`) to merge tables, then who (id, name, role), where (village,
  arrondissement, commune, département: `datahub/places.py`) and when. A form's start/end and GPS
  are the check-in/check-out of the visit it was filled in (blank without a visit); never a phone
  clock. Column names are unique (a question named like a fixed column shows its field name).
- **Scope** (`datahub/scope.py`, the single source): `scope_unit_ids(user)` = the user's
  `administrative_units` + `region` and everything below, `None` when attached to nothing (sees
  all; superusers too). `records_in`, `responses_in`, `worksites_in`, `edits_in` filter querysets;
  `narrowed(user, unit_id)` adds the page's unit filter and can only narrow.
  The unit filter is a cascade (`scope.unit_cascade`, `templates/datahub/_unit_filter.html`,
  `units/<id>/children/`): one list per level from the top of the user's scope; the form still
  sends one `unit`. The table scrolls inside a box sized to the window (header and first column
  frozen), so the column names and both scroll bars stay on screen (Brice, 22 Dec 2026).
- **Access**: `scope.CanManageDataMixin` (`can_manage_data`): desktop staff, plus the roles
  regional/national specialist, RdP and admin even when they are field agents. FT, FC and SC are
  refused. The record and response detail pages use it too, limited to the scope. Those roles land
  on the dashboard after sign-in (`mobile_views/index.py`) and the sidebar hides the form-design and
  user menus from them (`datahub_tags`: `can_manage_data`, `is_desktop_staff`).
- **Corrections**: `EditableSubmissionMixin` calls `datahub.audit.record_edits` in the same
  transaction as the save: one `AnswerEdit` per changed answer (who, when, field, old, new, the
  reason typed in `edit_reason`). Shown on the detail page and in the `edits` table. Never updated
  or deleted. Edits made by the agent from the phone (push) are not traced here.
- **Deleting rows** (`datahub/deletion.py`, Brice 24 Dec 2026, to clear test data): on the form
  tables and the check-ins only, for administrators (`deletion.can_delete` = the rule of
  `IsAdminMemberMixin`: superuser or group `Admin`, desktop), inside their scope and the page's
  filters. One button, "Delete the ticked rows", and a select-all box in the header (Brice, 27 Dec
  2026); with several pages, a link then extends the choice to the whole list (`which=all`). Two POST steps on `tables/<slug>/delete/`: the first shows `plan()` (a sub-project takes
  its follow-up forms, its site, the check-ins there and their photos; a follow-up form or a
  check-in goes alone), the second needs a reason, and the typed number of rows when deleting the
  whole list. `execute()` writes a `DeletionLog` in the same transaction with a copy of every
  deleted row (table `deletions`, read by unlimited users; `deletions/<id>/copy/` = Excel, one sheet
  per table). Photos and files are not kept. A check-in in progress is never deleted, nor a row
  that would take it away. Not a state change: nothing becomes `missed`. Never add a delete to
  validations, positions, corrections or deletions (they are traces).
- **API for Power BI** (`datahub/api.py`): `/<lang>/api/v1/data/tables/` (list),
  `…/<slug>/` (JSON, one object per row) and `…/<slug>/csv/`. Read-only, `CanReadData` =
  `can_manage_data`; with an API token (`MIS-…`, Django admin → API tokens) the rows are the
  token's user's scope. Same columns and filters as the page (`date_from`, `date_to`, `unit`);
  column names follow the language in the URL. Each table page shows its address and a Power BI
  query.
- **File answers** (photos, documents): link them with `Attachment.view_url`
  (`trackableobjects:attachment_file`, same access and scope as the data pages), never with
  `attachment.file.url`: the demo's private blob store has no public address and the page answers
  500 (Brice, 26 Dec 2026).
- `datahub/stats.py`: one function per dashboard block (sub-projects by stage and sector, forms
  received, check-ins week/month, waiting for validation by commune with the SC's name and the
  oldest wait, agents, sites). Information only: no action on that page (non-negotiable 5).
  "Sector" reads the answer named `secteur` (or `sector`).

## CDD cycle (`cdd/`)

Optional module (concept and build plan: `../CDD_MODULE_CONCEPT.md`, `../CDD_BUILD_PLAN.md`): a
community goes through a cycle of phases → activities → tasks, and MIS forms are the evidence of
tasks. Off unless `ProgrammeConfig.cdd_enabled` (Django admin, "CDD cycle"); migrations only add
tables and nullable columns, so production can carry it switched off.
- Template: `CycleTemplate` → `Phase` → `Activity` → `Task` (stable `key`, `depends_on`, due
  `planned_offset_days` after the start) → `TaskForm` (a record type or a follow-up event,
  `min_count`). Edited in the MIS designer (menu "Cycle CDD" → "Conception du cycle", `/cdd/designer/`).
- `Cycle` (community = unit at `cdd_community_level`, else the village level; one active cycle per
  community, numbered per community), `TaskProgress` (a person's decision only: done, closed without
  form, not applicable), `CycleEvent` (history). Change them through `cdd/services.py`.
- Answers carry `cdd_cycle` and `cdd_task_key` (the key, so they survive template edits).
- `cdd/progress.py` computes statuses, progress, current phase and warnings from plain data (rules
  CDD-1…CDD-8, tests in `tests/fieldmonitoring/test_cdd.py`); the app will mirror it. Warnings only,
  never a block (non-negotiable 5).
- MIS pages (`cdd/urls.py`, views in `cdd/infrastructure/views/`, templates in `templates/cdd/`;
  staff only, 404 while the module is off, sidebar menu only when on): designer tree with drag to
  reorder, task editor with its forms, warnings when facilitators of active cycles cannot fill a
  task's form (`cdd/designer.py`, CDD-12…CDD-15: every tree change raises the template version,
  task keys fixed once a cycle follows the template, no "starts after" loops); "Cycles par
  communauté": start cycles for several communities of a commune at once (assigns the FT/FC
  attached to each community or a unit above it, CDD-11), cycle page with progress, tasks, forms
  submitted, facilitators, suspend/close/reopen with a reason and history. Tests:
  `tests/fieldmonitoring/test_cdd_designer.py`.
- `manage.py seed_cdd_cycle [--group …] [--enable]`: example five-phase cycle and its forms (meeting
  minutes, diagnosis, priorities, committee, evaluation; sub-project phase on F1–F3). Idempotent.

## Material Design on this branch (MIS done, 1 Jan 2027)

Plan: `docs/MATERIAL_DESIGN_PLAN.html`. On `feature/cdd` the MIS runs on **Bootstrap 5.3 + our own
Material 3 stylesheet**; `develop` is still AdminLTE 3 / Bootstrap 4 until the lead developer moves
it. The app and the dashboard are not started. Look only: no flow, rule, API or model change.

- **Tokens:** `docs/design-tokens.json` is the single source (colours, type, shape, sizes).
  `python tools/material/build_tokens.py` writes `static/css/m3-tokens.css` and checks text contrast
  (WCAG AA); never edit the CSS by hand.
- **Look:** `static/css/material.css` draws Bootstrap 5 and the AdminLTE class names the templates
  still use (`main-sidebar`, `content-wrapper`, `info-box`, `small-box`, `card-tools`, `callout`,
  `btn-default`, `form-group`, `form-inline`, `input-group-prepend`…). Keep those names: it keeps
  merges from `develop` small. `static/js/material-shell.js` replaces AdminLTE's script (menu
  collapse, sub-menus, card collapse). `static/js/bootstrap-jquery-bridge.js` gives
  `$(…).modal('show')` and friends at once (Bootstrap 5 adds them only after the page has loaded).
- **Icons:** templates and stored form icons keep their `fa-*` names; `static/css/m3-icons.css`
  draws the Material Symbols glyph for each name in `tools/material/icons.json` from a small font
  subset. A new icon: add it to `icons.json` and run `tools/material/build_icons.py <full font>`
  (needs fontTools + brotli and the font from npm `@material-symbols/font-400`); unmapped names
  fall back to Font Awesome.
- **After every merge of `develop`:** run `python tools/material/bs5_migrate.py` (it rewrites
  Bootstrap 4 markup that came in: `data-toggle`, `ml-*`, `badge-*`, `custom-select`,
  `{% load bootstrap4 %}`…; safe to run again), then look at the pages the merge touched.
  `tests/test_material_design.py` fails while old markup is left.
- Forms: `django-bootstrap5` (`{% load django_bootstrap5 %}`, `wrapper_class=`), not
  `django-bootstrap4`. Class names built in Python or JS must be Bootstrap 5 too
  (`badge text-bg-…`, `ms-`/`me-`, `data-bs-…`).
- Nothing is loaded from a CDN: Bootstrap, DataTables, fonts and htmx are in `static/`. jQuery,
  Select2 and a few plugins still come from `static/AdminLTE/plugins/` (the AdminLTE CSS and script
  are no longer loaded).

## Domain model

| App | Models |
|---|---|
| `authorization` | `CustomUser` (`is_field_agent`, `phone_number`, M2M `administrative_units`), `AppSettings` singleton (`AppSettings.load()`) |
| `administrativelevels` | `AdministrativeLevel` (unique `order`, required), `AdministrativeUnit` tree (`parent`, `hierarchy_name` set in `save()`, `get_descendant_ids()`) |
| `trackableobjects` | `TrackableObject` (form template), `FollowUpEvent` (form linked to objects via `FollowUpEventTrackableObject`; linked to none = standalone form), `FollowUpEventDependency` (child hidden until parent answered for that instance), `TrackableObjectInstance` and `FollowUpEventResponse` (the answers) |
| `subprojects` | Older hard-coded module: `Subproject`, `Contractor`, `SiteVisit`, `ProgressUpdate`, … plus `SubprojectCustomField` forms. **`Attachment` stores files for all response types.** |
| `api` | `ApiToken` and the read-only `/api/v1/` ViewSets |

Access is by Django **groups**: objects, events and instances carry M2M `groups`, and an agent sees
an event only if they share a group and its dependencies are met. Instances with
`restrict_by_administrative_units=True` are visible only to agents assigned to an overlapping unit
(ancestors and descendants included). `display_id` gives the UI prefixes `TO-` / `FE-`.

## Dynamic forms (the core of the system)

Every `jsonForm` / `config_schema` **template** has this shape (a dict, not a list):

```json
{"form": [{"page": {"properties": {"name": {"type": "string"}}, "required": ["name"]},
           "options": {"fields": {"name": {"label": "Name", "order": 1, "dependencies": {…}}}}}]}
```

**Answers** (`TrackableObjectInstance.jsonForm`, `FollowUpEventResponse.jsonForm`) are a flat dict:
`{"name": "École B", "ok": true}`. Files are stored as the string `"Attachment"` plus a
`subprojects.Attachment(field_name=…)` row.

- Builder UI: `static/js/custom/schema_form.js` (jQuery; writes into `#config_schema`).
- Parser: `utils/json_form_parser.py`, `parse_custom_jsonschema()` builds a Django `Form`. Types
  include string/enum/multi/date, number, integer, boolean, file, geolocation, `trackable_object`,
  `administrative_level` (cascading select; `administrative_level_restriction` limits to the
  user's units).
- Display conditions: `dependencies.conditions` (equals, not_equals, contains, greater_than,
  less_than, between; AND/OR). Parent-form conditions (`is_parent_form`) are evaluated on the
  server, the rest in `static/js/custom/dynamic_form_runtime.js` (config from
  `templates/trackable_objects/_dynamic_form_config.html`).
- Saving answers: `utils/dynamic_form_io.py` (`build_json_form`). Tables and CSV/XLSX export:
  `utils/submission_table.py`, `utils/submission_export.py`.
- `identifier_field` names the answer key used as a record's label.

## Code layout conventions

- One class-based view per file: `<app>/infrastructure/views/` (desktop) and
  `<app>/infrastructure/mobile_views/` (agents). Forms in `<app>/infrastructure/forms/`, DRF in
  `<app>/api/`. Each `urls.py` imports views one by one.
- URL namespaces: `trackableobjects`, `subprojects`, `authorization`, `administrativelevels`, with
  nested `…:mobile:` and `…:api:`. All URLs are inside `i18n_patterns` (paths start `/fr/` or `/en/`).
- Templates in the root `templates/` by area, with `mobile/` and `partials/` subfolders.
- Permission mixins in `src/permissions.py`: `IsStaffMemberMixin`, `IsFieldAgentUserMixin`
  (optional `groups_required`); data pages use `datahub.scope.CanManageDataMixin`. Put one on every new view.
- Strings go through `gettext`; translations in `locale/fr/LC_MESSAGES/django.po`.
- Pre-commit: black + isort + flake8, line length 120; commitizen commit messages.

## Running locally

Docker (the image has GDAL; code mounted, `runserver` reloads):

```bash
docker compose up -d                  # PostGIS on localhost:5434 (5433 is the old field monitoring DB) + web on :8000
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser   # asks for email
```

Or a venv (the local one is `venv/`, Python 3.12; numpy 2.0 has no 3.13 wheels). GeoDjango loads the
system GDAL library at start-up, so without `sudo apt install gdal-bin libgdal-dev` every
`manage.py` command fails with "Could not find the GDAL library" (pip cannot provide it):

```bash
python3.12 -m venv venv && venv/bin/pip install -r requirements-dev.txt
cp .env.example .env                  # SECRET_KEY, DEBUG=True and DATABASE_URL; no edit to settings.py needed
docker compose up -d db
source venv/bin/activate && ./manage.py migrate && ./manage.py runserver
```

Settings come from the environment (`SECRET_KEY`, `DEBUG`, `DATABASE_URL`, `ALLOWED_HOSTS`,
`CSRF_TRUSTED_ORIGINS`, `MEDIA_ROOT`). Any `postgres://` URL runs on the PostGIS engine. The same
code serves production (government server) and the internal demo (Vercel + Neon).

Setup data: create `AdministrativeLevel`s first (`order` is required), then load units with
`manage.py sync_administrative_levels <excel>`. `create_administrative_levels_users` creates one
agent per unit and **prints passwords** — do not run it where output is logged.
`manage.py seed_test_setup [--sc-password …]` gives a local database the Benin levels, the agent
groups with their role and the level mapping (sample units only if the tree is empty).

APIs: field monitoring at `/api/v1/` (JWT from `/api/v1/auth/token/`, docs `/api/docs/`); MIS
read-only at `/fr/api/v1/` (JWT from `/fr/api/login/` or `MIS-…` API tokens, docs `/fr/api/v1/swagger/`).
`manage.py seed_demo` loads field monitoring demo data (its own small tree; empty databases only).
`manage.py run_jobs` runs the 20:00 auto-close and Monday warning (cron on a server).

## Deployments

- **Production:** government server (`mis.coso.gouv.bj`), deployed by Florentin from
  `mis-monitoring-prod` with `Dockerfile` + `deploy/` (Benin's stack: an example for another country,
  see `DEPLOYMENT.md`). Since 23 Dec 2026 `develop` holds everything that branch has.
- **Internal demo:** https://e3mis-demo.vercel.app — Vercel project `e3mis-demo`, container runtime
  (`Dockerfile.vercel`, `vercel.json`), Neon (PostGIS) and a private Vercel Blob store, Vercel Cron.
  Deploy with `vercel deploy --prod`. Migrate Neon right after a schema change, from this Mac:
  `vercel env pull <scratch file> --environment production`, run `manage.py migrate` with
  `DATABASE_URL` set to its `DATABASE_URL_UNPOOLED`, delete the file. Demo users are
  `<name>@example.org`; signing in on the deployed site is for the user, not for agents.
  Demo forms: `seed_suivi_chantier` (COSO sub-project forms) is loaded; the older `seed_demo_forms`
  samples exist but are detached from the tester group "Agents de terrain (démo)" (2026-10-08).

## Testing

```bash
docker compose run --rm web eval pytest -q       # or `pytest` from the venv; needs the db container
docker compose run --rm web django makemigrations --check --dry-run
```

The image's entrypoint is `run.sh` (`django …` = `manage.py …`, `eval …` = any command); `docker
compose exec web …` (container already up) bypasses it.

Files Django writes from the container (`makemigrations`, `compilemessages`) belong to root: `chown`
them back. The image has no `msgfmt`; compile translations on the host with
`msgfmt -o locale/fr/LC_MESSAGES/django.mo locale/fr/LC_MESSAGES/django.po`.

`tests/conftest.py` has the fixtures (desktop user, field agent in a group with a unit, a form, a
record, a follow-up). Tests cover every page for both roles, the field agent flows, the API and the
access rules. Seed forms in the dict shape above; a list makes the mobile views crash.

Adding a field with `auto_now_add` to an existing model makes `makemigrations` prompt (and hang
under a non-interactive shell): write that migration by hand with `preserve_default=False`.

## Access rules

- Pages: `src/permissions.py` — `IsStaffMemberMixin` (desktop), `IsFieldAgentUserMixin` (mobile),
  `IsAdminMemberMixin` (delete: superuser or `Admin` group). Every view needs one.
- `/api/v1/` is read-only for signed-in desktop users or API tokens (`MIS-…`); field agents are
  refused. DRF accepts API token, JWT and session (the MIS pages call their JSON endpoints with the
  session cookie). Never take the user's identity from a request parameter or header.
- `IsDjangoAdminMixin`: users who can open the Django admin (`is_staff`), for bulk operations.

## Field agent import (`authorization/agent_import/`)

"Import from Excel" on the field-agents page (`is_staff` only, Nov 2026; Florentin's, in `develop` since 23 Dec 2026).
`template.py` builds the .xlsx on each download: Instructions (with a worked example from the real
tree), Agents (one row per agent and unit: role/group/SC lists, then one column per level) and a
hidden Lists sheet. The agent's details go on their first row; rows below with the agent cells empty
add units to them (greyed by conditional formatting); a row with details starts a new agent unless it
repeats the agent above (same email, or no email and equal values; a differing value is an error).
The two-sheet template of early Nov 2026 is refused. The level lists cascade with OFFSET/VLOOKUP on
the parent's path (names joined by `|`): Excel and LibreOffice, not Google Sheets. `reader.py` reads
it back (headers in any language of `settings.LANGUAGES`, merged cells spread over their rows) and checks the grouping (unit rows
need their agent right above, no empty row in between); `importer.py` also refuses a unit given twice
to an agent or inside another of their units, and an agent split into two blocks. It runs every agent
through `CreateFieldAgentForm` inside one transaction, SCs first, so rules stay the page's: the
check is the same run rolled back. One group per agent, creation only, at most 200 agents
(~12 s), all or none. The shared password is asked after the check and hashed once for the file.
The Instructions sheet names the levels from `ProgrammeConfig` (`template.role_levels`), never
"village" or "commune": keep it so for other countries (test
`test_another_country_with_three_levels_uses_its_own_level_names`).
Do not add msgids already used by a non-lazy `verbose_name` (e.g. "Administrative units"): the
translated value lands in the model state and `makemigrations` sees a change.

## Unit import (`administrativelevels/unit_import/`)

"Import from Excel" on the administrative units page (`is_staff` only, Nov 2026), same flow as the
agent import. The template holds the current tree, one row per unit at the bottom of its branch
(the layout of `sync_administrative_levels` files, which are accepted too), plus an optional Zone
column. Add only: names are matched under their parent ignoring case and extra spaces; nothing is
renamed or deleted. A changed village zone also resets the radius of its worksites that have no
confirmed position. Two more optional columns, Male population and Female population (Dec 2026,
for F2's beneficiaries): whole numbers on village rows; a different number replaces the current one,
an empty cell keeps it; files without these columns are still read. `utils/xlsx_layout.py` sets row heights for wrapped text (Excel does not resize
rows written by openpyxl).

## Event attendance lists (`events/`)

Added Nov 2026 for the refugee symposium (10-11 Nov). Django admin users (`is_staff`) create an
event under Events, open or close its list (one open at a time), download the QR code, print a poster
(logo band, background colour) and export the list: PDF with the signatures (fpdf2; DejaVu font from `PDF_FONT_DIR`, package `fonts-dejavu-core` in both Dockerfiles; without
it only Latin-1 is written),
Excel without, and a blank PDF for paper signing. The public pages `/<lang>/e/<token>/` need no
sign-in: sign (finger signature as a PNG, stored in the database), "have I signed?" by email or phone,
and the attendees (number, shortened name, organisation only). One signature per email or phone per
day; the day is the programme's date (`ProgrammeConfig.tz`), not the phone's.

## Offline sync fields

Records, follow-up responses and attachments have `client_uuid` (phone-generated, unique),
records/follow-ups have `version` (bumped when answers change) and `schema_version` (the form's
version when filled). Trackable objects and follow-up events have `schema_version`, bumped when their
`jsonForm` changes (`VersionedSchemaMixin`, `SyncedAnswerMixin` in `trackableobjects/models.py`).

## Known issues (do not "discover" these again)

- `SECRET_KEY` is also the API-token pepper: changing it invalidates every API token.
- `TokenViewSet` (create/list/revoke API tokens) exists but is not routed.
- No view sets `TrackableObjectInstance.administrative_units` (admin only).
- `/api/v1/` sits inside `i18n_patterns`, so paths are `/fr/api/v1/…`.
- Several packages lack `__init__.py` (work as namespace packages). `identifier.sqlite` is a stray file.
- GDAL/GEOS must be on the machine running Django (the `Dockerfile` installs them; a venv does not).

## Working rules

- Stage files explicitly; do not `git add -A` (local-only files: `.env.local`, `.agents/`, `.claude/`).
- Finished phases merge directly into `develop` (Leonardo is lead developer).
- End commit messages with the `Co-Authored-By` line the session provides.
