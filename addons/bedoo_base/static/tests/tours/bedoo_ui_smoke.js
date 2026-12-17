/* bedoo backend smoke tour (Phase 3c): the OCA web_responsive layout and the
 * role-driven environment ribbon on the screens bedoo uses most. Started by
 * bedoo_base/tests/test_ui_smoke.py, once at desktop size and once at phone size.
 * The test creates the records named below. */

import {registry} from "@web/core/registry";

const CUSTOMER = "bedoo UI Smoke Customer";
const VENDOR = "bedoo UI Smoke Vendor";

function openFromAppMenu(query, item) {
    return [
        {
            content: "Open the app menu",
            trigger: ".o_grid_apps_menu__button",
            run: "click",
        },
        {
            content: `Search the menus for "${query}"`,
            trigger: ".app-menu-container .search-input input",
            // fill, not edit: edit confirms the input (Enter), which acts on the
            // highlighted result before the debounced search has run.
            run: `fill ${query}`,
        },
        {
            content: `Open "${item}"`,
            trigger: `.app-menu-container .search-item__link:contains(${item})`,
            run: "click",
        },
    ];
}

function statusIs(model, value, label) {
    return [
        {
            content: `Desktop: ${model} status bar on ${label}`,
            isActive: ["desktop"],
            trigger: `.o_form_view .o_form_statusbar .o_statusbar_status .o_arrow_button_current[data-value="${value}"]`,
        },
        {
            content: `Mobile: ${model} status bar shows ${label}`,
            isActive: ["mobile"],
            trigger: `.o_form_view .o_form_statusbar .o_statusbar_status:contains(${label})`,
        },
    ];
}

function openRecord(name) {
    return [
        {
            content: "Desktop: list view with a sticky header",
            isActive: ["desktop"],
            trigger: ".o_list_view .o_list_table thead th",
            run() {
                const thead = this.anchor.closest("thead");
                const position = getComputedStyle(thead).position;
                if (position !== "sticky") {
                    throw new Error(`list header is not sticky (position: ${position})`);
                }
            },
        },
        {
            content: `Desktop: open the record of ${name}`,
            isActive: ["desktop"],
            trigger: `.o_list_view .o_data_row:contains(${name}) .o_data_cell`,
            run: "click",
        },
        {
            content: `Mobile: open the record of ${name}`,
            isActive: ["mobile"],
            trigger: `.o_kanban_view .o_kanban_record:contains(${name}), .o_list_view .o_data_row:contains(${name}) .o_data_cell`,
            run: "click",
        },
    ];
}

registry.category("web_tour.tours").add("bedoo_ui_smoke", {
    steps: () => [
        {
            content: "The environment ribbon shows the dev role",
            trigger: ".test-ribbon:contains(DEV)",
        },
        {
            // The app menu closes on every action update: open it only once the
            // home action is shown, or that first update closes it again. (Client
            // actions such as Discuss have no .o_action class.)
            content: "Wait for the home action",
            trigger: ".o_action_manager:not(:empty)",
        },
        ...openFromAppMenu("Invoices", "Customers / Invoices"),
        ...openRecord(CUSTOMER),
        ...statusIs("Invoice", "posted", "Posted"),
        {
            content: "Invoice form: chatter",
            trigger: ".o_form_view .o-mail-Chatter",
        },
        ...openFromAppMenu("Purchase Orders", "Orders / Purchase Orders"),
        ...openRecord(VENDOR),
        ...statusIs("Purchase order", "purchase", "Purchase Order"),
        {
            content: "Purchase order form: chatter",
            trigger: ".o_form_view .o-mail-Chatter",
        },
    ],
});
