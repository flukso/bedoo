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

/* Click app icons one after the other, as a person does. web_responsive's icons are
 * links with a click handler; without preventDefault the browser follows the link and
 * the handler navigates too: every click opens the app twice, and from a changed form
 * that cannot be saved the navbar switched app while the form stayed. */
const APPS = [
    "account.menu_finance",
    "purchase.menu_purchase_root",
    "mail.menu_root_discuss",
    "base.menu_administration",
    "account.menu_finance",
    "spreadsheet_dashboard.spreadsheet_dashboard_menu_root",
];

function noErrorNotification(when) {
    return {
        content: `No error notification ${when}`,
        trigger: ".o_action_manager:not(:empty)",
        run() {
            const shown = [...document.querySelectorAll(".o_notification")].map((n) =>
                n.textContent.trim()
            );
            if (shown.length) {
                throw new Error(`notification shown ${when}: ${shown.join(" | ")}`);
            }
        },
    };
}

registry.category("web_tour.tours").add("bedoo_ui_app_icons", {
    steps: () => [
        {
            content: "Wait for the home action before using the app menu",
            trigger: ".o_action_manager:not(:empty)",
        },
        ...APPS.flatMap((xmlid) => [
            {
                content: "Open the app menu",
                trigger: ".o_grid_apps_menu__button",
                run: "click",
            },
            {
                content: `Click the app icon ${xmlid}`,
                trigger: `.app-menu-container a.o-app-menu-item[data-menu-xmlid="${xmlid}"]`,
                run: "click",
            },
            {
                content: `${xmlid} is open`,
                trigger: `.o_navbar .o_menu_brand:not(:empty), .o_main_navbar .o_menu_brand:not(:empty)`,
            },
            noErrorNotification(`after opening ${xmlid}`),
        ]),
        noErrorNotification("after the app icons"),
        // A changed form that cannot be saved (a new journal from the Invoicing
        // dashboard's "New") keeps the person on it, as with Odoo's own menu: the app
        // must not switch underneath it. Discarding the changes lets them leave.
        {
            content: "Open Invoicing",
            trigger: ".o_grid_apps_menu__button",
            run: "click",
        },
        {
            trigger: `.app-menu-container a.o-app-menu-item[data-menu-xmlid="account.menu_finance"]`,
            run: "click",
        },
        {
            content: "Dashboard: New (a journal)",
            trigger: ".o-kanban-button-new",
            run: "click",
        },
        {
            content: "Change the new journal without giving it a name",
            trigger: ".o_form_view .o_form_editable .o_field_widget[name=code] input",
            run: "edit XX",
        },
        {trigger: ".o_grid_apps_menu__button", run: "click"},
        {
            content: "Try to leave for Purchase",
            trigger: `.app-menu-container a.o-app-menu-item[data-menu-xmlid="purchase.menu_purchase_root"]`,
            run: "click",
        },
        {
            content: "Odoo refuses to leave the unsaved journal",
            trigger: ".o_notification:contains(Missing required fields)",
        },
        {
            content: "The journal form and the Invoicing app stay; the app did not half-switch",
            trigger: ".o_form_view .o_field_widget[name=code]",
            async run() {
                // The stray second navigation (the link's own href) lands later than
                // the refusal: give it time before looking at the navbar.
                await new Promise((resolve) => setTimeout(resolve, 1500));
                const brand = document.querySelector(".o_menu_brand")?.textContent.trim();
                if (brand !== "Invoicing") {
                    throw new Error(`the navbar switched to "${brand}" while the form stayed`);
                }
            },
        },
        {
            content: "Discard the changes",
            trigger: ".o_form_button_cancel",
            run: "click",
        },
        {trigger: ".o_kanban_view, .o_action_manager:not(:has(.o_form_view))"},
        {trigger: ".o_grid_apps_menu__button", run: "click"},
        {
            trigger: `.app-menu-container a.o-app-menu-item[data-menu-xmlid="purchase.menu_purchase_root"]`,
            run: "click",
        },
        {
            content: "Now Purchase opens",
            trigger: ".o_menu_brand:contains(Purchase)",
        },
    ],
});
