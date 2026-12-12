import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useChart } from "@web/core/utils/chart_hook";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

import { CashProjection } from "./cash";

const sum = (values) => values.reduce((a, b) => a + b, 0);

class AstraDashboard extends Component {
    static template = "nko_astra.Dashboard";
    static components = { CashProjection };
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = proxy({ key: "sales", busy: false });
        this.metrics = [
            { key: "sales", name: _t("Confirmed sales"), icon: "shopping_bag", color: "#50ebdd" },
            { key: "revenue", name: _t("Revenue"), icon: "payments", color: "#a998ff" },
            { key: "expenses", name: _t("Expenses"), icon: "receipt_long", color: "#ffb47f" },
            { key: "profit", name: _t("Net profit"), icon: "monitoring", color: "#71bbff" },
        ];
        this.balances = [
            { key: "cash", name: _t("Bank and cash"), icon: "account_balance" },
            { key: "receivable", name: _t("Receivables"), icon: "call_received" },
            { key: "payable", name: _t("Payables"), icon: "call_made" },
            { key: "overdue", name: _t("Overdue receivables"), icon: "schedule" },
        ];
        onWillStart(() => this.load(30));
        this.chart = useChart(() => this.chartConfig());
    }

    async load(days) {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            const data = await this.orm.call("sale.order", "get_astra_dashboard", [days]);
            this.money = new Intl.NumberFormat(undefined, {
                style: "currency", currency: data.currency, maximumFractionDigits: 0,
            }).format;
            this.exact = new Intl.NumberFormat(undefined, {
                style: "currency", currency: data.currency,
            }).format;
            for (const metric of this.metrics) {
                const series = data.series[metric.key];
                const current = series.slice(days);
                const prior = sum(series.slice(0, days));
                const total = sum(current);
                const change = prior ? (total - prior) / Math.abs(prior) * 100 : null;
                const low = Math.min(...current);
                const range = Math.max(...current) - low || 1;
                const points = current.map((v, i) =>
                    [100 * i / (days - 1), 28 - 25 * (v - low) / range].join(",")
                ).join(" ");
                data[metric.key] = { total, change, points };
            }
            data.margin = data.revenue.total ? data.profit.total / data.revenue.total * 100 : null;
            this.state.data = data;
        } finally {
            this.state.busy = false;
        }
    }

    open(item, partner, through) {
        const domain = [...this.state.data.domains[item.key]];
        if (through) {
            domain.push("|", ["date_maturity", "=", false], ["date_maturity", "<=", through]);
        }
        if (partner) {
            domain.push(["partner_id", "=", partner.id]);
        }
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: partner?.name || item.name,
            res_model: item.key === "sales" ? "sale.order" : "account.move.line",
            domain,
            views: [[false, "list"], [false, "form"]],
        });
    }

    date(iso, offset = 0) {
        return luxon.DateTime.fromISO(iso).plus({ days: offset }).toFormat("MMM d");
    }

    chartConfig() {
        const { data, key } = this.state;
        const metric = this.metrics.find((m) => m.key === key);
        const gradient = this.chart.ref().getContext("2d").createLinearGradient(0, 0, 0, 240);
        gradient.addColorStop(0, metric.color + "66");
        gradient.addColorStop(1, metric.color + "00");
        const days = data.days;
        const step = days === 365 ? 14 : days === 90 ? 3 : 1;
        const series = data.series[key];
        const labels = [];
        const current = [];
        const previous = [];
        for (let i = 0; i < days; i += step) {
            const end = Math.min(i + step, days);
            labels.push(this.date(data.start, i));
            current.push(sum(series.slice(days + i, days + end)));
            previous.push(sum(series.slice(i, end)));
        }
        return {
            type: "line",
            data: {
                labels,
                datasets: [
                    { label: metric.name, data: current, borderColor: metric.color,
                      backgroundColor: gradient, fill: "origin", borderWidth: 2.6 },
                    { label: _t("Previous period"), data: previous, borderColor: "#9589d4",
                      borderDash: [5, 5], borderWidth: 1.6 },
                ],
            },
            options: {
                responsive: true, maintainAspectRatio: false, animation: false,
                interaction: { intersect: false, mode: "index" },
                elements: { point: { radius: 0, hoverRadius: 5 }, line: { cubicInterpolationMode: "monotone" } },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        padding: 12, backgroundColor: "#192541", displayColors: false,
                        callbacks: {
                            label: (ctx) => {
                                const i = ctx.dataIndex * step - ctx.datasetIndex * days;
                                return this.date(data.start, i) + " · " + this.exact(ctx.raw);
                            },
                        },
                    },
                },
                scales: {
                    x: { grid: { display: false }, ticks: { color: "#94a7c4", maxTicksLimit: 8, maxRotation: 0 } },
                    y: {
                        grid: { color: "#a1beff19" }, beginAtZero: true,
                        ticks: { color: "#94a7c4", maxTicksLimit: 6, callback: this.money },
                    },
                },
            },
        };
    }
}

registry.category("actions").add("nko_astra.dashboard", AstraDashboard);
