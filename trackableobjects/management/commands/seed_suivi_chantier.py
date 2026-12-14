"""The four worksite follow-up forms specified by the COSO team (Brice, 7 Oct 2026).

Source: ``BJ-GoG-COSO-Formulaires_Application_Suivi_Chantier_07102026.xlsx``, updated by
``…_05112026.xlsx`` (F1 E&S questions 1.14–1.15, so the later F1 numbers moved by two; F2 decimal
rates, worker limits, 2.22 "NA") and ``…_04122026.xlsx`` (sub-component, related investments,
reservations at "Constat d'achèvement", beneficiaries, social audit, guarantee retention, final
acceptance). Field labels keep the spreadsheet wording; question numbers are in the comments.

Questions asked "as long as the answer has not been Yes" or carried from one form to the next look
at ``previous:<field>`` (the latest earlier answer among the sub-project's follow-ups, see
``trackableobjects/form_context.py``); the social audit uses the same field names in F2, F3 and F4
for that reason. 2.10.3 is a warning only (Brice, 11 Dec 2026).

- F1 Identification is the *record* (trackable object "Sous-projet"): filled once, at the first
  visit. It creates the worksite visits attach to; its coordinates wait for a supervisor's
  confirmation (lifecycle.create_worksite).
- F2 Inspection, F3 Réception provisoire, F4 Suivi post-réception are follow-ups opened by the
  sub-project's stage (lifecycle.py):

      works ──F2 "Travaux achevés"──▶ acceptance ──F3 prononcée──▶ accepted (F4 only)
        │                               │  ▲
        │                               F3 ajournée → postponed (F2 and F3 stay open)
        └──F2 arrêt définitif──▶ terminated (no forms; a supervisor can reopen)

Check-in data (2.1, 3.1, 4.1) comes from the visit the form is linked to (visit_forms.py); the
village's zone (1.9) is shown by the app under the village. 1.19 ≥ 1.18 uses the ``min_field``
validator (field_api/validation.py). A rate lower than at the last visit (2.9, 2.10) warns
the agent and asks why (2.10.1). Not covered yet: alerts to supervisors (lower rates, children on
site 2.17), waiting for who should be alerted and how.

Idempotent: forms are matched by name and updated in place (their schema version goes up when the
questions change). Run with ``--group`` to give them to the group of agents who fill them.
"""
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.db import transaction

from administrativelevels.models import AdministrativeLevel
from trackableobjects.models import FollowUpEvent, FollowUpEventTrackableObject, TrackableObject

from .seed_demo_forms import DEMO_GROUP, form

RECORD = "Sous-projet"
F2, F3, F4 = "Inspection du chantier", "Réception provisoire", "Suivi post-réception"

STAGES = [
    {"key": "works", "label": "Travaux en cours"},
    {"key": "acceptance", "label": "Réception à faire"},
    {"key": "postponed", "label": "Réception ajournée"},
    {"key": "accepted", "label": "Réceptionné provisoirement"},
    {"key": "terminated", "label": "Terminé (résilié)"},
]

# Réf. secteurs (codes kept in the comments for matching with the sub-project dashboard).
SECTORS = {
    "Agropastoralisme": [  # S01
        "Couloirs de passage", "Aires de pâturage", "Couloirs et aires de pâturage", "Hydraulique pastorale",
        "Mares", "Retenues d'eau", "Infrastructures d'élevage", "Formation",
    ],
    "Pistes rurales": ["Pistes", "Ouvrages de franchissement", "Pistes et ouvrages"],  # S02
    "Eau et assainissement": [  # S03
        "Eau potable", "Hygiène et assainissement", "Assainissement pluvial", "Déchets solides",
    ],
    "Économie locale": [  # S04
        "Transformation", "Maraîchage", "Marchés ruraux", "Petit élevage", "Stockage", "Artisanat",
        "Production agricole", "AGR", "Petits commerces", "Bas-fonds", "Pisciculture",
    ],
    "Éducation": ["Écoles", "Alphabétisation", "Cantines scolaires"],  # S05
    "Éclairage public": ["Lampadaires solaires"],  # S06
    "Jeunesse et sport": [  # S07
        "Infrastructures sportives", "Équipements sportifs", "Maisons des jeunes", "Espaces de loisirs",
        "Animation culturelle",
    ],
    "Santé": ["Centres de santé", "Équipements médicaux"],  # S08
}


def cond(field, value="", operator="equals", logic=None, **extra):
    """One display condition; ``logic`` joins it to the *next* one (left to right, as the MIS)."""
    return {"field": field, "operator": operator, "value": value, **({"logic": logic} if logic else {}), **extra}


def shown(*conditions):
    return {"dependencies": {"conditions": list(conditions)}}


def when(field, value, operator="equals"):
    return shown(cond(field, value, operator))


def yes(field):
    return when(field, "true")


def text(label, **extra):
    return {"type": "string"}, {"label": label, **extra}


def textarea(label, **extra):
    return {"type": "string", "display": "textarea"}, {"label": label, **extra}


def choice(label, values, **extra):
    return {"type": "string", "enum": list(values)}, {"label": label, **extra}


def multi(label, values, **extra):
    return {"type": "string", "multi": list(values)}, {"label": label, **extra}


def yes_no(label, **extra):
    return {"type": "bool"}, {"label": label, **extra}


def number(label, minimum=0, maximum=None, **extra):
    validators = {"min_value": minimum}
    if maximum is not None:
        validators["max_value"] = maximum
    return {"type": "integer", "validators": validators}, {"label": label, **extra}


def decimal(label, minimum=0, maximum=None, **extra):
    """A number that may have decimals, e.g. an execution rate of 42.5 % (Brice, 5 Nov 2026)."""
    prop, options = number(label, minimum, maximum, **extra)
    return {**prop, "type": "number"}, options


def at_total(field_spec, other, minimum=1):
    """With another answer, at least ``minimum`` (``total_with``), e.g. men + women > 0."""
    prop, options = field_spec
    return {**prop, "validators": {**prop.get("validators", {}), "total_with": other, "total_min": minimum}}, options


def at_most(field_spec, other):
    """Not more than another answer of the form (``max_field``), e.g. women ≤ workers present."""
    prop, options = field_spec
    return {**prop, "validators": {**prop.get("validators", {}), "max_field": other}}, options


def day(label, validators=None, **extra):
    return {"type": "string", "format": "date", **({"validators": validators} if validators else {})}, {
        "label": label, **extra,
    }


def photo(label, **extra):
    return {"type": "file"}, {"label": label, **extra}


def warn(conditions, message):
    """A warning under the field in the app (never blocks; the server ignores it)."""
    return {"conditions": conditions, "message": message}


def build(rows):
    """``[(name, (property, options), required), …]`` → a one-page MIS schema."""
    fields = [(name, prop, opts) for name, (prop, opts), _ in rows]
    return form(fields, required=[name for name, _, required in rows if required])


def identification(village_order):
    rows = [
        ("nom", text("Nom du sous-projet"), True),  # 1.1
        ("financement", choice("Financement", ["FI", "FA1", "FA2"]), True),  # 1.2
        ("sous_composante", choice("Sous-composante", SUB_COMPONENTS), True),  # 1.2.1
        ("secteur", choice("Secteur", SECTORS), True),  # 1.3
    ]
    for index, (sector, subsectors) in enumerate(SECTORS.items(), start=1):  # 1.4, filtered by 1.3
        rows.append((f"sous_secteur_s{index:02d}", choice("Sous-secteur", subsectors, **when("secteur", sector)), True))
    rows += [
        ("investissements_connexes", related_investments(), True),  # 1.4.1
        ("investissement_autre", text("Préciser l'autre investissement connexe",
                                      **when("investissements_connexes", OTHER_INVESTMENT, "contains")), True),  # 1.4.2
        ("cout_previsionnel", number("Coût prévisionnel du sous-projet (FCFA)", minimum=1), True),  # 1.4.3
    ]
    # A village and nothing else: the worksite and its check-in radius hang off the village
    # (field test, 15 Oct: regions and communes were being picked). Only villages of the agent's
    # own units are offered (field test, 29 Oct: the whole country was listed).
    unit_validators = (
        {"max_admin_level_order": str(village_order), "min_admin_level_order": str(village_order)}
        if village_order
        else {}
    )
    unit_validators["administrative_level_restriction"] = "true"
    rows += [
        # 1.5–1.8: one cascading choice, département → commune → arrondissement → village.
        ("village", ({"type": "administrative_level", "validators": unit_validators},
                     {"label": "Village", "help": "Département, commune, arrondissement puis village"}), True),
        ("site_physique", yes_no("Le sous-projet a-t-il un site physique ?"), True),  # 1.10
        # 1.11 (and 1.12, the accuracy, kept with it). Asked for every sub-project: without a
        # physical site, the agent stands at a public place in the village (Brice's answer).
        ("position", ({"type": "geolocation"}, {
            "label": "Coordonnées GPS du site (prises au centre)",
            "help": "Sans site physique : prenez la position d'un lieu public du village.",
        }), True),
        ("maitrise_ouvrage", choice("Mode de maîtrise d'ouvrage", ["MOC", "MODC"]), True),  # 1.13
        # 1.14–1.15: environmental and social safeguards (Brice, 5 Nov 2026).
        ("screening_es", yes_no("Le sous-projet a-t-il fait objet d'un screening E&S ?"), True),  # 1.14
        ("categorie_es", choice("Catégorie E&S du sous-projet", ES_CATEGORIES, **yes("screening_es")), True),  # 1.15
        # 1.16–1.19 apply to every sub-project, with or without a physical site (Brice, 5 Nov 2026).
        ("entreprise", text("Entreprise titulaire"), True),  # 1.16
        ("montant", number("Montant du marché (FCFA)", minimum=1), True),  # 1.17
        ("date_demarrage", day("Date de l'ordre de service de démarrage"), True),  # 1.18
        ("date_fin_prevue", day("Date prévue de fin des travaux", {"min_field": "date_demarrage"}), True),  # 1.19 ≥ 1.18
        ("photo_initiale_1", photo("Photo de l'état initial du site (1)", **yes("site_physique")), True),  # 1.20
        ("photo_initiale_2", photo("Photo de l'état initial du site (2)", **yes("site_physique")), True),
    ]
    return build(rows)


ES_CATEGORIES = ["SMES", "Prescription E&S", "EIES simp", "EIES app"]

GIE = "1.2b – Appui aux GIE"
SUB_COMPONENTS = [
    "1.1 – Infrastructures résilientes au climat", "1.2a – Marchés ruraux", GIE, "1.3 – Cohésion sociale et jeunesse",
]

# Réf. investissements connexes (1.4.1). Answers keep the labels; codes for the sub-project dashboard.
INVESTMENTS = {
    "C01": "Bureau-magasin", "C02": "Bloc de latrines", "C03": "Douches", "C04": "Dispositif de lavage des mains",
    "C05": "Cantine scolaire (cuisine, réfectoire)", "C06": "Logement du personnel",
    "C07": "Paillote / apatam (attente, réunion)", "C08": "Incinérateur", "C09": "Clôture et portail",
    "C10": "Rampe d'accès (personnes handicapées)", "C11": "Boutiques", "C12": "Hangar / abri de travail",
    "C13": "Magasin de stockage", "C14": "Aire de séchage", "C15": "Boucherie / aire d'abattage",
    "C16": "Local technique", "C20": "Point d'eau (forage ou PEA)",
    "C21": "Raccordement au réseau d'eau (SONEB, SAEP)", "C22": "Château d'eau / réservoir", "C23": "Abreuvoirs",
    "C24": "Bornes-fontaines", "C25": "Aire de lavage / lavoir",
    "C26": "Système d'irrigation / prise d'eau pour maraîchage",
    "C30": "Système solaire photovoltaïque (bâtiment, pompe)", "C31": "Lampadaires / éclairage solaire",
    "C32": "Groupe électrogène", "C40": "Mobilier scolaire (tables-bancs, bureaux)",
    "C41": "Mobilier (bancs, tables, chaises)", "C42": "Équipements médicaux",
    "C43": "Équipements sportifs (poteaux, filets, maillots, ballons)", "C44": "Matériel de sonorisation",
    "C45": "Matériel informatique", "C46": "Équipements et matériels d'exploitation",
    "C47": "Équipements de protection individuelle", "C50": "Ouvrages de franchissement (dalot, pont, radier)",
    "C51": "Caniveaux / ouvrages de drainage", "C52": "Remblais d'accès / traitement des points critiques",
    "C53": "Bornes / balises de délimitation", "C54": "Point de gestion des déchets", "C55": "Bouche d'incendie",
    "C56": "Tribune / gradins", "C57": "Vestiaires", "C58": "Aires de jeux (pétanque, hand-ball, volley-ball)",
    "C59": "Plantation d'arbres / espace vert", "C60": "Parc de vaccination",
    "C61": "Parcelle fourragère / aire de pâturage",
    "C62": "Ouvrages hydrauliques connexes (diguettes, déversoir, canaux)",
    "C66": "Parc à bétail / quai d'embarquement", "C67": "Bâtiment d'élevage (poulailler, bergerie, cages)",
    "C68": "Matériel didactique", "C70": "Formation / sensibilisation des bénéficiaires",
    "C71": "Mise en place d'un comité de gestion", "C72": "Animaux / alevins / noyaux reproducteurs",
    "C73": "Intrants (semences, engrais, aliments, produits vétérinaires)",
}
OTHER_INVESTMENT, NO_INVESTMENT = "Autre (préciser)", "Aucun investissement connexe"  # C98, C99
RELATED = {  # sub-sector → codes, in display order
    "Couloirs de passage": ["C53", "C59", "C20", "C23", "C61", "C71", "C70"],
    "Aires de pâturage": ["C53", "C59", "C20", "C23", "C61", "C60", "C71", "C70"],
    "Couloirs et aires de pâturage": ["C53", "C59", "C20", "C23", "C61", "C60", "C71", "C70"],
    "Hydraulique pastorale": ["C22", "C30", "C32", "C16", "C23", "C24", "C25", "C26", "C09", "C71", "C70"],
    "Mares": ["C62", "C23", "C26", "C20", "C30", "C09", "C59", "C71"],
    "Retenues d'eau": ["C62", "C23", "C26", "C09", "C59", "C71"],
    "Infrastructures d'élevage": ["C09", "C20", "C23", "C60", "C66", "C15", "C02", "C46", "C71"],
    "Formation": ["C46", "C47", "C73"],
    "Pistes": ["C52", "C50", "C51"],
    "Ouvrages de franchissement": ["C52", "C51"],
    "Pistes et ouvrages": ["C52", "C51"],
    "Eau potable": ["C22", "C30", "C16", "C24", "C25", "C09", "C21", "C71"],
    "Hygiène et assainissement": ["C03", "C04", "C20", "C22", "C31", "C54", "C71"],
    "Assainissement pluvial": ["C52", "C50"],
    "Déchets solides": ["C54", "C46", "C47", "C70", "C71"],
    "Transformation": ["C46", "C70", "C47", "C14", "C12", "C13", "C20", "C30", "C02"],
    "Maraîchage": ["C26", "C20", "C22", "C30", "C09", "C46", "C47", "C70", "C73", "C71"],
    "Marchés ruraux": ["C12", "C11", "C02", "C03", "C31", "C54", "C55", "C09", "C20", "C21", "C22", "C24", "C13",
                       "C15", "C23", "C66", "C10", "C71"],
    "Petit élevage": ["C67", "C46", "C23", "C72", "C73", "C70", "C47"],
    "Stockage": ["C14", "C02", "C30", "C31", "C20", "C46", "C09", "C71"],
    "Artisanat": ["C46", "C47", "C70", "C12"],
    "Production agricole": ["C46", "C26", "C47", "C73", "C70"],
    "AGR": ["C46", "C70", "C47", "C12", "C30"],
    "Petits commerces": ["C46", "C41", "C47", "C70"],
    "Bas-fonds": ["C62", "C26", "C46", "C73", "C70", "C71"],
    "Pisciculture": ["C20", "C09", "C46", "C72", "C73", "C70"],
    "Écoles": ["C01", "C02", "C04", "C40", "C68", "C05", "C20", "C22", "C30", "C31", "C09", "C10", "C06"],
    "Alphabétisation": ["C40", "C68", "C02", "C07", "C30", "C31", "C20", "C70"],
    "Cantines scolaires": ["C46", "C20", "C13", "C04"],
    "Lampadaires solaires": ["C30", "C71"],
    "Infrastructures sportives": ["C43", "C58", "C53", "C09", "C56", "C57", "C41", "C02", "C31", "C20"],
    "Équipements sportifs": ["C58", "C53", "C47"],
    "Maisons des jeunes": ["C41", "C44", "C45", "C02", "C31", "C30", "C07", "C58", "C09", "C20"],
    "Espaces de loisirs": ["C07", "C12", "C41", "C31", "C30", "C58", "C59", "C09", "C02"],
    "Animation culturelle": ["C44", "C46", "C30", "C32", "C41", "C70"],
    "Centres de santé": ["C42", "C41", "C02", "C03", "C08", "C07", "C20", "C22", "C24", "C30", "C31", "C09", "C06",
                         "C10"],
    "Équipements médicaux": ["C41", "C08", "C30"],
}


def related_investments():
    """1.4.1: one question; its choices follow the sub-sector (``choices_by``), plus "Autre" and the
    exclusive "Aucun". The full list stays in the schema so the MIS screens accept every answer."""
    rules = []
    for index, subsectors in enumerate(SECTORS.values(), start=1):
        for subsector in subsectors:
            choices = [INVESTMENTS[code] for code in RELATED[subsector]] + [OTHER_INVESTMENT, NO_INVESTMENT]
            rules.append({"conditions": [cond(f"sous_secteur_s{index:02d}", subsector)], "choices": choices})
    everything = [INVESTMENTS[code] for code in sorted(INVESTMENTS)] + [OTHER_INVESTMENT, NO_INVESTMENT]
    prop, options = multi("Investissements connexes du sous-projet (en plus de l'investissement principal)",
                          everything, choices_by=rules)
    return {**prop, "validators": {"exclusive": NO_INVESTMENT}}, options

PHASES = [
    "Installation de chantier", "Terrassement-fondations", "Gros œuvre", "Second œuvre-finitions",
    "Constat d'achèvement", "Travaux achevés", "Travaux arrêtés",
]
STOPPED, DONE, COMPLETION = "Travaux arrêtés", "Travaux achevés", "Constat d'achèvement"
TEMPORARY, DEFINITIVE = "Temporaire (suspension)", "Définitif (résiliation)"
STOP_REASONS = [
    "Défaillance de l'entreprise", "Défaut de paiement", "Indisponibilité des matériaux", "Intempéries",
    "Litige foncier", "Opposition ou conflit communautaire", "Insécurité", "Problème technique ou de conception",
    "Décision du maître d'ouvrage", "Autre",
]
DELAY_CAUSES = [
    "Défaillance de l'entreprise", "Matériaux", "Paiement", "Intempéries", "Litige foncier", "Insécurité", "Autre",
]


def beneficiaries(sex, population):
    """2.3.7 / 2.3.8: the village's population, unless the sub-project supports a GIE (its members,
    typed by the agent). Without a population on the village, the agent types it too."""
    prop, options = number(f"Nombre de bénéficiaires – {sex}", **when("phase", DONE))
    options["help"] = f"Population du village (référentiel). Appui aux GIE : membres {sex} du GIE."
    options["auto"] = [{
        "conditions": [cond("record:sous_composante", GIE, "is_not"), cond(f"unit:{population}", "", "not_empty")],
        "from": f"unit:{population}",
    }]
    return prop, options


def social_audit(*conditions):
    """2.3.9 / 3.10.1 / 4.2.5: asked until the answer is Yes, from form to form (same field names)."""
    return [
        ("audit_social", yes_no("L'audit social a-t-il été réalisé ?",
                                **shown(*conditions, cond("previous:audit_social", "true", "is_not"))), True),
        ("audit_date", day("Date de l'audit social", {"max": "today"}, **yes("audit_social")), True),
    ]


def lower_than_last(field):
    return warn([cond(field, "", "less_than", ref=f"previous:{field}")],
                f"Inférieur au taux de la visite précédente ({{previous:{field}}} %).")


def inspection():
    on_site = yes("entreprise_presente")
    return build([
        ("phase", choice("Phase des travaux", PHASES), True),  # 2.3
        # 2.3.1–2.3.5: reservations are now recorded at "Constat d'achèvement" (4 Dec 2026).
        ("constat_date", day("Date du constat d'achèvement", {"max": "today"}, **when("phase", COMPLETION)), True),
        ("reserves_emises", yes_no("Des réserves ont-elles été émises lors du constat d'achèvement ?",
                                   **when("phase", COMPLETION)), True),  # 2.3.2
        ("reserves", textarea("Liste des réserves", **yes("reserves_emises")), True),  # 2.3.3
        ("delai_reserves", number("Délai de levée des réserves (jours)", minimum=1,
                                  **yes("reserves_emises")), True),  # 2.3.4
        ("reserves_levees", choice("Les réserves émises au constat d'achèvement ont-elles été levées ?",
                                   ["Toutes", "En partie", "Aucune"], **shown(
                                       cond("previous:reserves_emises", "true"),
                                       cond("previous:reserves_levees", "Toutes", "is_not"))), True),  # 2.3.5
        ("infrastructures", number("Nombre d'infrastructures individuelles construites ou réhabilitées sur le site",
                                   minimum=1, **shown(cond("phase", DONE), cond("record:site_physique", "true"))),
         True),  # 2.3.6
        ("beneficiaires_hommes", beneficiaries("hommes", "population_male"), True),  # 2.3.7
        ("beneficiaires_femmes", at_total(beneficiaries("femmes", "population_female"), "beneficiaires_hommes"),
         True),  # 2.3.8, 2.3.7 + 2.3.8 > 0
        *social_audit(cond("phase", COMPLETION, logic="OR"), cond("phase", DONE)),  # 2.3.9, 2.3.10
        ("arret_date", day("Date de l'arrêt des travaux", {"max": "today"}, **when("phase", STOPPED)), True),  # 2.4
        ("arret_nature", choice("Nature de l'arrêt", [TEMPORARY, DEFINITIVE], **when("phase", STOPPED)), True),  # 2.5
        ("arret_raisons", multi("Raisons de l'arrêt", STOP_REASONS, **when("phase", STOPPED)), True),  # 2.6
        ("arret_raison_autre", text("Préciser l'autre raison", **when("arret_raisons", "Autre", "contains")), True),
        ("reprise_date", day("Date probable de reprise des travaux", {"min": "today"},
                             **when("arret_nature", TEMPORARY)), True),  # 2.8
        ("taux_physique", decimal("Taux d'exécution physique (%)", maximum=100,
                                  warnings=[lower_than_last("taux_physique")]), True),  # 2.9
        ("taux_financier", decimal("Taux d'exécution financier (%)", maximum=100,
                                   warnings=[lower_than_last("taux_financier")]), True),  # 2.10
        ("baisse_raison", textarea("Raison de la baisse du ou des taux par rapport à la visite précédente", **shown(
            cond("taux_physique", "", "less_than", logic="OR", ref="previous:taux_physique"),
            cond("taux_financier", "", "less_than", ref="previous:taux_financier"))), True),  # 2.10.1
        ("retenue_garantie", choice("Une retenue de garantie est-elle prélevée sur les paiements de l'entreprise ?",
                                    ["Oui", "Non", "Ne sait pas"], **shown(
                                        cond("phase", DONE), cond("previous:retenue_garantie", "", "is_empty"))),
         True),  # 2.10.2
        # 2.10.3: at completion the financial rate should be 100 − the retention; a warning only.
        ("retenue_taux", decimal("Taux de la retenue de garantie (%)", maximum=10, **when("retenue_garantie", "Oui"),
                                 warnings=[warn([
                                     cond("phase", DONE),
                                     cond("taux_financier", "", "not_equals", ref="retenue_taux",
                                          ref_scale=-1, ref_offset=100),
                                 ], "À l'achèvement, le taux d'exécution financier attendu est 100 % moins la "
                                    "retenue de garantie. Vérifiez les deux taux.")]), True),
        ("entreprise_presente", yes_no("L'entreprise est-elle présente sur le chantier ?"), True),  # 2.11
        ("conducteur_present", yes_no("Le conducteur des travaux est-il présent ?", **on_site), True),  # 2.12
        ("ouvriers", number("Nombre d'ouvriers présents", **on_site), True),  # 2.13
        # 2.14–2.17 are part of 2.13: none can be more than the workers present (Brice, 5 Nov 2026).
        ("ouvriers_locaux", at_most(number("dont main-d'œuvre locale", **on_site), "ouvriers"), True),  # 2.14
        ("ouvriers_femmes", at_most(number("dont femmes", **on_site), "ouvriers"), True),  # 2.15
        ("ouvriers_jeunes", at_most(number("dont jeunes (moins de 35 ans)", **on_site), "ouvriers"), True),  # 2.16
        ("ouvriers_enfants", at_most(number("dont enfants (moins de 18 ans)", **on_site), "ouvriers"), True),  # 2.17
        ("heures_respectees", choice("Les heures réglementaires de travail sont-elles respectées ?",
                                     ["Oui", "Non", "Ne sait pas"], **on_site), True),  # 2.18
        ("responsable_hse", yes_no(
            "Le chantier dispose-t-il d'un responsable HSE ou d'une personne qui en fait office ?"), True),  # 2.19
        ("epi", choice("Port des EPI par les ouvriers", ["Tous", "Une partie", "Aucun"], **on_site), True),  # 2.20
        ("pharmacie", yes_no("Une boîte à pharmacie est-elle présente sur le chantier ?"), True),  # 2.21
        ("signalisation", choice("Des panneaux de signalisation temporaire sont-ils installés ?",
                                 ["Oui", "Non", "NA"]), True),  # 2.22, NA added on 5 Nov 2026
        ("travaux_hauteur", yes_no("Des travaux en hauteur sont-ils réalisés ?"), True),  # 2.23
        ("antichute", multi("Dispositifs antichute utilisés", [
            "Ligne de vie", "Harnais de sécurité", "Nacelle", "Échafaudage avec garde-corps", "Aucun",
        ], **yes("travaux_hauteur")), True),  # 2.24
        ("dechets", choice("Gestion des déchets de chantier", ["Satisfaisante", "Insuffisante"]), True),  # 2.25
        ("incident", yes_no("Un incident ou accident est-il survenu depuis la dernière visite ?"), True),  # 2.26
        ("incident_description", textarea("Décrire l'incident ou l'accident", **yes("incident")), True),  # 2.27
        ("autre_probleme", yes_no("Un autre problème est-il survenu depuis la dernière visite ?"), True),  # 2.28
        ("probleme_description", textarea("Décrire le problème", **yes("autre_probleme")), True),  # 2.29
        ("retard", yes_no("Les travaux accusent-ils un retard ?"), True),  # 2.30
        ("retard_causes", multi("Causes du retard", DELAY_CAUSES, **yes("retard")), True),  # 2.31
        ("instructions", textarea("Instructions données à l'entreprise"), False),  # 2.32
        ("photo_1", photo("Photo du chantier (1)"), True),  # 2.33: two at least
        ("photo_2", photo("Photo du chantier (2)"), True),
    ])


PRONOUNCED, POSTPONED = "Prononcée", "Ajournée"
# Decisions before 4 Dec 2026 (reservations moved to F2); kept in the stage rules for old answers.
WITHOUT_RESERVES, WITH_RESERVES = "Prononcée sans réserves", "Prononcée avec réserves"
RESERVE_STATUSES = ["Aucune réserve", "Toutes levées", "En partie levées", "Non levées"]


def handover():
    reserves_status = choice("Statut des réserves émises au constat d'achèvement", RESERVE_STATUSES, auto=[
        {"conditions": [cond("previous:reserves_emises", "true", "is_not")], "value": "Aucune réserve"},
        {"conditions": [cond("previous:reserves_levees", "Toutes")], "value": "Toutes levées"},
        {"conditions": [cond("previous:reserves_levees", "En partie")], "value": "En partie levées"},
        {"value": "Non levées"},
    ])
    return build([
        ("statut_reserves", reserves_status, False),  # 3.2.1, from F2
        ("date_reception", day("Date de la réception", {"max": "today"}), True),  # 3.3
        ("parties", multi("Parties présentes", [
            "Commune", "Entreprise", "Bureau de contrôle", "SETCO", "Comité ou bénéficiaires",
            "Services déconcentrés de l'État", "Autre",
        ]), True),  # 3.4
        ("decision", choice("Décision", [PRONOUNCED, POSTPONED]), True),  # 3.5 (3.6, 3.7 moved to F2)
        ("motif_ajournement", textarea("Motif de l'ajournement", **when("decision", POSTPONED)), True),  # 3.8
        ("date_nouvelle_reception", day("Date prévue de la nouvelle réception",
                                        **when("decision", POSTPONED)), True),  # 3.9
        ("proces_verbal", photo("Procès-verbal signé", **when("decision", PRONOUNCED)), True),  # 3.10
        *social_audit(),  # 3.10.1, 3.10.2: until Yes, carried from 2.3.9
        ("photo_1", photo("Photo de l'ouvrage achevé (1)"), True),  # 3.11: two at least
        ("photo_2", photo("Photo de l'ouvrage achevé (2)"), True),
    ])


def post_handover():
    final = yes("reception_definitive")
    return build([
        ("reception_definitive", yes_no("La réception définitive a-t-elle été prononcée ?",
                                        **when("previous:reception_definitive", "true", "is_not")), True),  # 4.2.1
        ("date_reception_definitive", day("Date de la réception définitive", {
            "max": "today", "min_field": "previous:date_reception",
            "min_field_label": "Date de la réception provisoire",
        }, **final), True),  # 4.2.2
        ("proces_verbal_definitif", photo("Procès-verbal de réception définitive", **final), False),  # 4.2.3
        ("garantie_levee", yes_no(
            "La garantie du prestataire a-t-elle été levée (restitution de la retenue de garantie ou mainlevée "
            "de la caution) ?", **shown(
                cond("reception_definitive", "true", logic="OR"), cond("previous:reception_definitive", "true"),
                cond("previous:garantie_levee", "true", "is_not"))), True),  # 4.2.4
        *social_audit(),  # 4.2.5, 4.2.6: until Yes, carried from 3.10.1
        ("etat", choice("État de fonctionnement", [
            "Fonctionnel", "Partiellement fonctionnel", "Non fonctionnel",
        ]), True),  # 4.3
        ("causes", textarea("Causes du dysfonctionnement", **when("etat", "Fonctionnel", "not_equals")), True),  # 4.4
        ("degradations", yes_no("Des dégradations sont-elles constatées ?"), True),  # 4.5
        ("degradations_description", textarea("Décrire les dégradations", **yes("degradations")), True),  # 4.6
        ("comite", yes_no("Un comité de gestion est-il en place ?"), True),  # 4.7
        ("comite_fonctionnel", yes_no("Le comité de gestion est-il fonctionnel ?", **yes("comite")), True),  # 4.8
        ("entretien", yes_no("Un dispositif d'entretien est-il en place ?"), True),  # 4.9
        ("entretien_responsable", choice("Responsable de l'entretien", [
            "Comité de gestion", "Commune", "Prestataire privé", "Autre",
        ], **yes("entretien")), True),  # 4.10
        ("usagers", number("Nombre estimé d'usagers"), True),  # 4.11
        ("photo_1", photo("Photo de l'ouvrage (1)"), True),  # 4.12: two at least
        ("photo_2", photo("Photo de l'ouvrage (2)"), True),
    ])


EVENTS = [
    # name, description, schema builder, open in stages, stage rules (first match wins)
    (F2, "À chaque visite, après le pointage, jusqu'à la réception provisoire.", inspection,
     ["works", "acceptance", "postponed"], [
         {"field": "arret_nature", "operator": "equals", "value": DEFINITIVE, "to": "terminated"},
         {"field": "phase", "operator": "equals", "value": DONE, "to": "acceptance"},
     ]),
    (F3, "Une fois les travaux achevés. À reprendre si la réception est ajournée.", handover,
     ["acceptance", "postponed"], [
         {"field": "decision", "operator": "equals", "value": PRONOUNCED, "to": "accepted"},
         {"field": "decision", "operator": "equals", "value": WITHOUT_RESERVES, "to": "accepted"},
         {"field": "decision", "operator": "equals", "value": WITH_RESERVES, "to": "accepted"},
         {"field": "decision", "operator": "equals", "value": POSTPONED, "to": "postponed"},
     ]),
    (F4, "À chaque visite après la réception provisoire, sans limite de durée.", post_handover,
     ["accepted"], []),
]


class Command(BaseCommand):
    help = "Create or update the sub-project forms (identification, inspection, handover, post-handover)."

    def add_arguments(self, parser):
        parser.add_argument("--group", default=DEMO_GROUP, help="Group of the agents who fill the forms.")
        parser.add_argument("--village-level-order", type=int,
                            help="Order of the village administrative level (default: the deepest level).")

    @transaction.atomic
    def handle(self, *args, **options):
        group, _ = Group.objects.get_or_create(name=options["group"])
        village_order = options["village_level_order"] or (
            AdministrativeLevel.objects.order_by("-order").values_list("order", flat=True).first()
        )
        record, created = TrackableObject.objects.get_or_create(name=RECORD, defaults={"description": ""})
        record.description = "Identification du sous-projet, renseignée une fois lors de la première visite."
        record.identifier_field = "nom"
        record.icon = "fa-hard-hat"
        record.color = "amber"
        record.stages = STAGES
        record.creates_worksite = True
        record.jsonForm = identification(village_order)
        record.save()
        record.groups.add(group)
        self.stdout.write(f"{'Created' if created else 'Updated'} {RECORD}")

        base = FollowUpEvent.objects.order_by("-order").values_list("order", flat=True).first() or 0
        for index, (name, description, schema, stages, rules) in enumerate(EVENTS, start=1):
            event, created = FollowUpEvent.objects.get_or_create(
                name=name, defaults={"description": description, "order": base + index}
            )
            event.description = description
            event.is_one_off = False
            event.is_active = True
            event.stages = stages
            event.stage_rules = rules
            event.jsonForm = schema()
            event.save()
            event.groups.add(group)
            FollowUpEventTrackableObject.objects.get_or_create(follow_up_event=event, trackable_object=record)
            self.stdout.write(f"{'Created' if created else 'Updated'} {name}")
