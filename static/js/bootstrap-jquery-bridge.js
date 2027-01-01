/*
 * Bootstrap 5 adds its jQuery plugins ($(...).modal('show') …) only when the page has finished
 * loading. The MIS scripts call them earlier, while the page is still being read, so the same
 * plugins are defined here at once. Bootstrap replaces them with its own later; both do the same.
 */
(function ($, bootstrap) {
    'use strict';
    if (!$ || !bootstrap) { return; }

    var plugins = {
        modal: 'Modal', toast: 'Toast', tooltip: 'Tooltip', popover: 'Popover',
        collapse: 'Collapse', dropdown: 'Dropdown', tab: 'Tab', alert: 'Alert'
    };
    // What Bootstrap 4 did when the plugin was called without a method name.
    var defaults = {modal: 'show', collapse: 'toggle'};

    Object.keys(plugins).forEach(function (name) {
        var Component = bootstrap[plugins[name]];
        if (!Component) { return; }
        $.fn[name] = function (config) {
            return this.each(function () {
                var options = typeof config === 'object' && config ? config : undefined;
                var instance = Component.getOrCreateInstance(this, options);
                var method = typeof config === 'string' ? config : (options && options.show === false ? null : defaults[name]);
                if (method && typeof instance[method] === 'function') {
                    instance[method]();
                }
            });
        };
    });
})(window.jQuery, window.bootstrap);
