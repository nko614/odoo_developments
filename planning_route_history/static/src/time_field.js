import { formatDateTime } from "@web/core/l10n/dates";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

import { Component, useProps, xml } from "@odoo/owl";

const { DateTime } = luxon;

/**
 * Read-only time of a datetime (e.g. "7:45 AM"), the full date and time as tooltip: for lists
 * where every row is on the same day, like the stops of a route.
 */
export class TimeField extends Component {
    static template = xml`<span t-att-title="this.fullValue()" t-out="this.time()"/>`;
    props = useProps(standardFieldProps);

    time() {
        const value = this.props.record.data[this.props.name];
        return value ? value.toLocaleString(DateTime.TIME_SIMPLE) : "";
    }

    fullValue() {
        return formatDateTime(this.props.record.data[this.props.name]);
    }
}

registry.category("fields").add("route_time", {
    component: TimeField,
    supportedTypes: ["datetime"],
    listViewWidth: 90,
});
