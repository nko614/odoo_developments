/*global L*/

import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { mapView } from "@web_map/map_view/map_view";
import { MapModel } from "@web_map/map_view/map_model";
import { MapRenderer } from "@web_map/map_view/map_renderer";

const COLORS = ["#007E82", "#2563EB", "#814968", "#F4A460", "#30C381", "#2C8397"];
const PLANNED_COLOR = "#374151";
const OFF_ROUTE_COLOR = "#DC2626";

/**
 * Map of routes (planning.route) or of route stops (planning.route.stop). The standard map draws the
 * records' partners (start location or customers); this view adds the planned route as a
 * dashed line, the driven path as a solid line and the parts of it off the route in red.
 */
export class RouteMapModel extends MapModel {
    async _fetchData(metaData) {
        const data = await super._fetchData(metaData);
        const routeIds =
            metaData.resModel === "planning.route"
                ? data.records.map((record) => record.id)
                : [...new Set(data.records.map((record) => record.route_id.id))];
        data.paths = routeIds.length
            ? await this.orm.call("planning.route", "get_map_paths", [routeIds])
            : {};
        return data;
    }

    /**
     * No user position: its address would head the list of a route's stops.
     */
    async _fetchUserPosition(data) {
        data.userPosition = { address: "" };
    }
}

export class RouteMapRenderer extends MapRenderer {
    addRoutes() {
        super.addRoutes();
        Object.values(this.props.model.data.paths).forEach(({ planned, actual, off_route }, index) => {
            // Planned line drawn last, so it stays visible where the driver followed it.
            this.polylines.push(
                L.polyline(actual, {
                    interactive: false,
                    color: COLORS[index % COLORS.length],
                    weight: 5,
                    opacity: 0.75,
                }).addTo(this.leafletMap),
                L.polyline(planned, {
                    interactive: false,
                    color: PLANNED_COLOR,
                    weight: 3,
                    dashArray: "6 8",
                }).addTo(this.leafletMap),
                ...off_route.map((path) =>
                    L.polyline(path, {
                        interactive: false,
                        color: OFF_ROUTE_COLOR,
                        weight: 5,
                    }).addTo(this.leafletMap)
                )
            );
        });
        this.legend?.remove();
        this.legend = this.addLegend(Object.keys(this.props.model.data.paths).length);
    }

    addLegend(routeCount) {
        const legend = L.control({ position: "bottomleft" });
        legend.onAdd = () => {
            const div = L.DomUtil.create("div", "bg-white rounded p-2 small shadow-sm");
            for (const [label, style] of [
                [_t("Planned route"), `dashed ${PLANNED_COLOR}`],
                routeCount > 1
                    ? [_t("Actual route (one color per route)"), "solid #9CA3AF"]
                    : [_t("Actual route"), `solid ${COLORS[0]}`],
                [_t("Off route (over 500 m for over 10 minutes)"), `solid ${OFF_ROUTE_COLOR}`],
            ]) {
                const row = L.DomUtil.create("div", "d-flex align-items-center gap-2", div);
                const line = L.DomUtil.create("span", "d-inline-block", row);
                line.style.cssText = `width: 28px; border-top: 4px ${style};`;
                L.DomUtil.create("span", "", row).textContent = label;
            }
            return div;
        };
        return legend.addTo(this.leafletMap);
    }

    /**
     * Fit the map on the routes (start location, stops and driven path) rather than on the
     * user's own position.
     */
    getLatLng() {
        const latLngs = Object.values(this.props.model.data.paths).flatMap((path) => [
            ...path.planned,
            ...path.actual,
        ]);
        return latLngs.length ? L.latLngBounds(latLngs) : super.getLatLng();
    }
}

registry.category("views").add("planning_route_map", {
    ...mapView,
    Model: RouteMapModel,
    Renderer: RouteMapRenderer,
});
