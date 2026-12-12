import { Component, proxy, t, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { useChart } from "@web/core/utils/chart_hook";

export function projectCash({ cash, fixed, receipts }, delay) {
    let balance = cash;
    const values = fixed.map((value, i) => {
        balance += value + (receipts[i - delay] || 0);
        return Number(balance.toFixed(6));
    });
    const minimum = Math.min(...values);
    return {
        values,
        minimum,
        low: values.indexOf(minimum),
        shortfall: values.findIndex((v) => v < 0),
    };
}

export class CashProjection extends Component {
    static template = "nko_astra.CashProjection";
    props = useProps({
        data: t.object(), money: t.function(), exact: t.function(), onOpen: t.function(),
    });

    setup() {
        this.state = proxy({ delay: 15 });
        this.chart = useChart(() => this.config());
    }

    day(index) {
        return luxon.DateTime.fromISO(this.props.data.today).plus({ days: index });
    }

    forecast() {
        return projectCash(this.props.data, this.state.delay);
    }

    config() {
        const { data, exact, money } = this.props;
        const forecast = this.forecast();
        const baseline = projectCash(data, 0);
        const color = forecast.minimum < 0 ? "#ff91a1" : "#50ebdd";
        return {
            type: "line",
            data: {
                labels: forecast.values.map((v, i) => this.day(i).toFormat("MMM d")),
                datasets: [
                    {
                        label: _t("With delay"), data: forecast.values,
                        borderColor: color, backgroundColor: color + "1f", fill: "+1",
                        pointRadius: forecast.values.map((v, i) => i === forecast.low ? 5 : 0),
                        pointBackgroundColor: color, borderWidth: 2.5,
                    },
                    {
                        label: _t("On time"), data: baseline.values,
                        borderColor: "#b29aff", borderDash: [5, 5], borderWidth: 2,
                    },
                ],
            },
            options: {
                responsive: true, maintainAspectRatio: false, animation: false,
                interaction: { mode: "index", intersect: false },
                elements: { line: { stepped: true }, point: { radius: 0, hoverRadius: 4 } },
                plugins: {
                    legend: { display: false },
                    tooltip: { callbacks: { label: (ctx) => ctx.dataset.label + "  " + exact(ctx.raw) } },
                },
                scales: {
                    x: { grid: { display: false }, ticks: { color: "#94a7c4", maxTicksLimit: 7, maxRotation: 0 } },
                    y: {
                        grid: { color: (ctx) => ctx.tick.value === 0 ? "#ff91a1" : "#a1beff19" },
                        ticks: { color: "#94a7c4", maxTicksLimit: 6, callback: money },
                    },
                },
            },
        };
    }
}
