/*
 * Page shell behaviour that AdminLTE's script used to give: the navigation rail (open, collapse,
 * sub-menus) and collapsible cards. Plain DOM, no jQuery needed.
 */
(function () {
    'use strict';

    var KEY = 'mis.rail.collapsed';
    var body = document.body;
    var narrow = window.matchMedia('(max-width: 991.98px)');

    function stored() {
        try { return window.localStorage.getItem(KEY) === '1'; } catch (e) { return false; }
    }

    function store(value) {
        try { window.localStorage.setItem(KEY, value ? '1' : '0'); } catch (e) { /* private mode */ }
    }

    if (stored() && !narrow.matches) {
        body.classList.add('sidebar-collapse');
    }

    document.addEventListener('click', function (event) {
        var target = event.target.closest('[data-widget="pushmenu"], .sidebar-scrim');
        if (target) {
            event.preventDefault();
            if (narrow.matches) {
                body.classList.toggle('sidebar-open');
            } else {
                store(body.classList.toggle('sidebar-collapse'));
            }
            return;
        }

        var parent = event.target.closest('.nav-sidebar .nav-item > a.nav-link');
        if (parent && parent.parentElement.querySelector(':scope > .nav-treeview')) {
            event.preventDefault();
            // A collapsed rail shows icons only: open it so the sub-menu can be read.
            if (body.classList.contains('sidebar-collapse') && !narrow.matches) {
                body.classList.remove('sidebar-collapse');
                store(false);
                parent.parentElement.classList.add('menu-open');
            } else {
                parent.parentElement.classList.toggle('menu-open');
            }
            return;
        }

        var collapse = event.target.closest('[data-card-widget="collapse"]');
        if (collapse) {
            event.preventDefault();
            var card = collapse.closest('.card');
            if (card) {
                card.classList.toggle('collapsed-card');
                var icon = collapse.querySelector('i');
                if (icon) {
                    icon.classList.toggle('fa-plus');
                    icon.classList.toggle('fa-minus');
                }
            }
        }
    });

    narrow.addEventListener('change', function () {
        body.classList.remove('sidebar-open');
    });
})();
