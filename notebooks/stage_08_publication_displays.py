"""Render internal Stage 08 displays from checksum-pinned, existing evidence.

The renderer reads archived scores and selected event values. It does not call
scientific scorers, prediction routines, model training, or data providers.
"""

import csv
import hashlib
import json
import shutil
from collections import defaultdict
from datetime import date, timedelta
from math import isclose
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
from matplotlib.ticker import FuncFormatter

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "outputs/stage_08_publication_v1"
INTERIM = "data/interim"
TABLES = "outputs/tables"
TRAIN = f"{INTERIM}/stage_07_final_development_v1"
LOCK = f"{INTERIM}/stage_07_prediction_lock_v1/snapshot/predictions.csv"
INDEPENDENT = f"{INTERIM}/stage_07_independent_v1/report.json"
DEVELOPMENT = f"{TABLES}/stage_06_lstm_v1/consolidated"
DIAGNOSTICS = f"{TABLES}/stage_06_lstm_v1/diagnostics"
CANDIDATES = f"{TABLES}/stage_03_catchment_screen_candidates.csv"
ELIGIBILITY = f"{TABLES}/stage_03_modelling_eligibility_v1.csv"
GATE_AUDIT = f"{INTERIM}/stage_07_gate_c_v1/evidence_audit.json"

PINS = {
    INDEPENDENT: "95529a984c690bd2d5130e90871429c206a3241539a0f8adec4d8b14fc8f5e2c",
    LOCK: "058b7861d16e17aa90dea9c7d174b84f7b435d73d717f8a4e91963c7228d7517",
    f"{TRAIN}/gate_c_freeze.json": "dd73dea2b8526389712375692467bf17f9aed59c4282164e590179f87eb81f06",
    f"{DEVELOPMENT}/report.json": "ffe33b1e5833a89037b2fb7b7d652135595cffb236b73051d9af150b22dfb86f",
    f"{DIAGNOSTICS}/report.json": "99fe84d3e3f405c74859435da07ba9fa303a1e1d2c8f5e2c21df10a06b3cf0df",
    GATE_AUDIT: "886a8a92dad4f72823b7884ea9a5717c153416d1f3e478636d8b22d4b34d9886",
    CANDIDATES: "a9bab3d012529e336fbae17487fb3066b554b2c0d1da7fa09aec7ef929180e1b",
    ELIGIBILITY: "027eebc73b77967d37a9aaee4516abbdfd5ba03d23155b9f42c8ea30d6f3e2f4",
}
SENSITIVITY = (
    ("s1_scores", "9e4e924301dce59dd6892cf47870153633a5b28819176b7d2f70488e056b820b"),
    ("s2_scores", "6464828ae50e338be4e7ab1e2389e644847bbe5dc08b2b25c4ce20e5ba0e5648"),
    ("s3_scores", "0885d7fefb513434ce8c3fc9f80d1d7e71a85b8798eca6d7e4c2d297783460f4"),
    ("s4_scores", "096a02af71b56672a7901090a4df1950476ee44a863976bc733235223a111fdb"),
    ("s5_scores", "a397bedf90a504491f83257307d4c7d582ab04c528b13fc52b3ca77e0b29ff23"),
    ("s6_era", "2752164d05cbf7f4d73d8368f46519dd4f13b5f08bd2cbc9240112cc2edad685"),
)
SLOTS = ("regional_reference", "B1", "B2", "E1", "E2", "E3", "E4")
DAYMET, PARDIG, MEDIAN, INK = "#0072B2", "#D55E00", "#666C73", "#182633"
COLORS = dict(zip(SLOTS, (MEDIAN, DAYMET, PARDIG, DAYMET, PARDIG, DAYMET, PARDIG)))
LABELS = dict(zip(SLOTS, ("Regional median", "Daymet Ridge", "PARDIG-LR Ridge",
                         "Daymet XGBoost", "PARDIG-LR XGBoost", "Daymet LSTM", "PARDIG-LR LSTM")))
STYLES = dict(zip(SLOTS, (":", (0, (3, 2, 1, 2)), (0, (3, 2, 1, 2)), "--", "--", "-", "-")))
FLOWS = {"all_flow": "All flow", "high_flow": "High flow"}
PAIRS = {"E2-E1": "XGBoost", "E4-E3": "LSTM"}
STRATA = {
    "continental_or_mixed": "Continental / mixed",
    "humid_lowland": "Humid lowland",
    "semi_arid": "Semi-arid",
    "snow_dominated_mountain": "Snow-dominated mountain",
    "wet_maritime": "Wet maritime",
}
STRATUM_COLORS = ("#6D4C99", "#007872", "#9C6900", "#355D90", "#853759")

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9,
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.labelcolor": INK, "axes.edgecolor": "#546371", "axes.titlesize": 10,
    "axes.titleweight": "bold", "text.color": INK, "xtick.color": INK, "ytick.color": INK,
    "figure.facecolor": "white", "grid.color": "#DFE6EC",
    "grid.linewidth": 0.55, "svg.fonttype": "none", "svg.hashsalt": "HydroShift-US-stage08-v1",
    "pdf.fonttype": 42, "savefig.facecolor": "white",
})


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def need(condition, message):
    if not condition:
        raise ValueError(message)


class Evidence:
    def __init__(self):
        self.sources = {}
        self.dependencies = defaultdict(set)
        self.display = ""
        self.report = self.json(INDEPENDENT)
        self.index = {Path(ref["path"]).name: ref for ref in self.report["artifacts"].values()}
        self.gate = self.json(f"{TRAIN}/gate_c_freeze.json")["sha256"]
        self.development = self.json(f"{DEVELOPMENT}/report.json")
        self.diagnostics = self.json(f"{DIAGNOSTICS}/report.json")

    def path(self, relative, expected=None):
        path = ROOT / relative
        expected = expected or PINS[relative]
        if relative not in self.sources:
            actual = sha(path)
            need(actual == expected, f"Checksum mismatch: {relative}")
            self.sources[relative] = actual
        need(self.sources[relative] == expected, f"Conflicting pins: {relative}")
        if self.display:
            self.dependencies[self.display].add(relative)
        return path

    def json(self, relative, expected=None):
        return json.loads(self.path(relative, expected).read_text())

    def stage7(self, name):
        ref = self.index[name]
        return self.path(ref["path"], ref["sha256"])

    def rows(self, name):
        return list(read_rows(self.stage7(name)))

    def frozen(self, name):
        return self.json(name, self.gate[name])

    def development_table(self, name):
        return self.path(f"{DEVELOPMENT}/{name}", self.development["tables"][name]["sha256"])


def read_rows(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream)


def select(rows, **fields):
    return [row for row in rows if all(row[key] == value for key, value in fields.items())]


def keyed(rows, *fields):
    result = {tuple(row[key] for key in fields): row for row in rows}
    need(len(result) == len(rows), f"Repeated report key: {fields}")
    return result


def csv_table(path, rows):
    need(rows, f"No rows for {path}")
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def md_table(head, rows):
    return "\n".join("| " + " | ".join(str(value).replace("|", "\\|") for value in row) + " |"
                     for row in (head, ["---"] * len(head), *rows))


def write_table(name, blocks):
    path = PACKAGE / "tables" / f"{name}.md"
    path.write_text("\n\n".join(blocks) + "\n")


def restore_table(name, path):
    destination = PACKAGE / "tables" / f"{name}.csv"
    shutil.copyfile(path, destination)
    need(sha(destination) == sha(path), f"Table copy differs: {destination.name}")


def output_figure(figure, stem):
    for extension, metadata in (
        ("pdf", {"Creator": "HydroShift-US", "CreationDate": None, "ModDate": None}),
        ("svg", {"Creator": "HydroShift-US", "Date": None}),
        ("png", {"Software": "HydroShift-US"}),
    ):
        figure.savefig(PACKAGE / "figures" / f"{stem}.{extension}", dpi=400, metadata=metadata)
    plt.close(figure)


def publication_inputs(evidence):
    configuration = evidence.frozen(f"{TRAIN}/final_configuration.json")
    geometry = evidence.frozen(f"{INTERIM}/stage_07_predictors_v1/predictor_bundle/spatial_disposition.json")
    primary = evidence.frozen(f"{TRAIN}/primary_population.json")["cases"]
    strict = {row["gauge_id"] for row in evidence.frozen(f"{TRAIN}/stricter_population.json")["cases"]}
    held = evidence.frozen(f"{TRAIN}/held_population.json")["cases"]
    candidates = list(read_rows(evidence.path(CANDIDATES)))
    context = keyed(candidates, "gauge_id")
    dev = list(read_rows(evidence.path(ELIGIBILITY)))
    development_gauges = set(configuration["training"]["gauge_case_counts"])
    need(development_gauges <= {x["gauge_id"] for x in dev}, "Incomplete development roster")
    need(len(candidates) == 671 and len(dev) == 30 and len(development_gauges) == 27, "Development counts changed")
    need(len(primary) == 24 and len(strict) == 15 and len(held) == 1, "Protected counts changed")
    need(strict <= {row["gauge_id"] for row in primary}, "Stricter subset is not nested")
    roster = []
    for row in dev:
        gauge = row["gauge_id"]
        meta = context[(gauge,)]
        roster.append(dict(gauge_id=gauge, group_id=row["group_id"], stratum=row["stratum"],
                           zone=meta["geographic_zone"], scope="Development" if gauge in development_gauges else "Development hold",
                           stricter="No", longitude=meta["gauge_lon"], latitude=meta["gauge_lat"],
                           area_disagreement=row["area_definition_disagreement_over_10_percent"],
                           disposition=row["spatial_support_hold_reason"] or row["spatial_support_status"]))
    for row in primary + held:
        gauge = row["gauge_id"]
        meta = geometry[gauge]
        scope = "Protected hold" if row is held[0] else "Independent primary"
        disposition = meta["primary_hold_reasons"] or meta["strict_subset_exclusions"]
        roster.append(dict(gauge_id=gauge, group_id=row["group_id"], stratum=row["stratum"],
                           zone=context[(gauge,)]["geographic_zone"], scope=scope,
                           stricter="Yes" if gauge in strict else "No", longitude=meta["archive_lon"],
                           latitude=meta["archive_lat"], area_disagreement=abs(meta["fabric_minus_gages2_fraction"]) > 0.10,
                           disposition=" / ".join(disposition) or "Eligible"))
    need(len(keyed(roster, "gauge_id")) == 55, "Development and protected rosters overlap")
    return candidates, roster


def title(figure, content, subtitle):
    figure.text(.055, .97, content, fontsize=16, fontweight="bold", va="top")
    figure.text(.055, .914, subtitle, fontsize=9, va="top", color="#4B5D6B")


def box(ax, x, y, width, height, text, fill="#F1F5F8", edge="#8092A3", fontsize=9):
    patch = FancyBboxPatch((x, y), width, height, boxstyle="round,pad=0.01,rounding_size=0.015",
                           transform=ax.transAxes, facecolor=fill, edgecolor=edge, linewidth=.9)
    ax.add_patch(patch)
    ax.text(x + width / 2, y + height / 2, text, fontsize=fontsize, ha="center", va="center",
            transform=ax.transAxes)


def arrow(ax, start, end):
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=9, linewidth=.9,
                                 color="#637787", transform=ax.transAxes))


def figure_one(evidence):
    candidates, roster = publication_inputs(evidence)
    population = evidence.json(GATE_AUDIT)["population"]
    figure, (map_ax, flow_ax) = plt.subplots(1, 2, figsize=(10.2, 4.8), gridspec_kw={"width_ratios": [1.4, 1]})
    figure.subplots_adjust(top=.82, bottom=.22, left=.09, right=.98, wspace=.16)
    title(figure, "Study catchments and group separation", "Archived CAMELS-US outlet coordinates · no new spatial data")
    map_ax.scatter([float(x["gauge_lon"]) for x in candidates], [float(x["gauge_lat"]) for x in candidates],
                   s=7, c="#CFD9E2", marker=".", label="CAMELS-US outlets (671)", zorder=2)
    styles = (("Development", None, "o", "#006B68", 30, "Development (27)"),
              ("Independent primary", "No", "o", "#72439A", 34, "Independent primary outside stricter subset (9)"),
              ("Independent primary", "Yes", "D", "#72439A", 34, "Fixed stricter subset (15)"),
              ("Development hold", None, "x", "#006B68", 44, "Development hold (3)"),
              ("Protected hold", None, "X", "#8F4A24", 50, "Protected hold (1)"))
    for role, strict, marker, color, size, label in styles:
        group = [row for row in roster if row["scope"] == role and (strict is None or row["stricter"] == strict)]
        map_ax.scatter([float(x["longitude"]) for x in group], [float(x["latitude"]) for x in group],
                       s=size, c=color, marker=marker, linewidths=1, label=label, zorder=3)
    map_ax.set(xlabel="Longitude (°E)", ylabel="Latitude (°N)", xlim=(-127, -65), ylim=(23, 51))
    map_ax.grid(zorder=0)
    map_ax.set_title("a   Spatial distribution", loc="left")
    handles, labels = map_ax.get_legend_handles_labels()
    figure.legend(handles, labels, loc="lower center", bbox_to_anchor=(.5, .028), ncol=3, frameon=False, fontsize=8)
    flow_ax.set_axis_off()
    flow_ax.set_title("b   Frozen group and cohort audit", loc="left")
    box(flow_ax, .05, .79, .9, .16, f"{population['catalog_gauges']} catchments\n{population['connectivity_groups']} connectivity groups")
    box(flow_ax, .01, .49, .47, .19, "30 development groups\n33 gauges including links")
    box(flow_ax, .52, .49, .47, .19, f"{population['protected_candidate_groups']} candidate groups\n{population['protected_candidate_gauges']} gauges", fill="#F4EFF8")
    box(flow_ax, .01, .19, .47, .19, "27 primary + 3 held\nfrom 30 inspected gauges", fill="#E8F4F2")
    box(flow_ax, .52, .19, .47, .19, "25 frozen groups\n24 primary + 1 held", fill="#F4EFF8")
    box(flow_ax, .52, .008, .47, .105, "15 within stricter subset", fill="#F4EFF8")
    for start, end in [((.44, .79), (.25, .69)), ((.56, .79), (.75, .69)),
                       ((.25, .49), (.25, .39)), ((.75, .49), (.75, .39)), ((.75, .19), (.75, .12))]:
        arrow(flow_ax, start, end)
    output_figure(figure, "figure_01_catchments")
    return roster


def figure_two(evidence):
    evidence.frozen(f"{TRAIN}/final_configuration.json")
    protocol = "docs/stage_07_final_development_training.md"
    evidence.path(protocol, evidence.gate[protocol])
    evidence.stage7("pre_scoring_prediction_lock.json")
    evidence.stage7("post_scoring_prediction_lock.json")
    figure, (a, b) = plt.subplots(1, 2, figsize=(10.2, 5.1))
    figure.subplots_adjust(left=.055, right=.975, top=.82, bottom=.11, wspace=.16)
    title(figure, "Matched precipitation substitution", "Retrospective calendar labels d−90 through d−1 for discharge on label d")
    for ax, label in [(a, "a   Shared design"), (b, "b   Independent spatial evaluation")]:
        ax.set_axis_off()
        ax.set_title(label, loc="left")
    box(a, .12, .76, .76, .15, "Four common weather variables\nand two terrain variables")
    box(a, .02, .48, .45, .15, "Daymet precipitation\nDaily basin forcing", "#E8F3FA", DAYMET)
    box(a, .53, .48, .45, .15, "PARDIG-LR precipitation\nUTC right-endpoint depth", "#FBEFE7", PARDIG)
    box(a, .02, .21, .45, .16, "Daymet model arms\nRidge, XGBoost, LSTM", "#E8F3FA", DAYMET)
    box(a, .53, .21, .45, .16, "PARDIG-LR model arms\nRidge, XGBoost, LSTM", "#FBEFE7", PARDIG)
    box(a, .24, .01, .52, .12, "One shared regional median")
    for start, end in [((.48, .76), (.48, .42)), ((.52, .76), (.52, .42)),
                       ((.48, .42), (.34, .38)), ((.52, .42), (.68, .38)),
                       ((.24, .48), (.24, .38)), ((.76, .48), (.76, .38))]:
        arrow(a, start, end)
    steps = [("27 development basins\nFreeze configuration and fit"),
             ("24 spatially withheld basins\nLock 138,096 prediction keys and replay"),
             ("Join the 24 authorized outcomes\n135,388 matched basin-days"),
             ("Score the same cases in all seven slots\nEqual-basin MAE and paired intervals")]
    for j, label in enumerate(steps):
        y = .76 - j * .22
        box(b, .07, y, .86, .15, label)
        if j < len(steps) - 1:
            arrow(b, (.50, y), (.50, y - .062))
    figure.text(.06, .023, "Historical observation windows and PARDIG-LR upstream reconstruction timing remain unresolved.",
                color="#4B5D6B", fontsize=8)
    output_figure(figure, "figure_02_workflow")


def model_legend(figure, **kwargs):
    handles = [Line2D([], [], marker="o", linestyle="none", color=c, label=l)
               for c, l in [(MEDIAN, "Regional median"), (DAYMET, "Daymet"), (PARDIG, "PARDIG-LR")]]
    figure.legend(handles=handles, ncol=3, frameon=False, **kwargs)


def figure_three(evidence):
    rows = evidence.rows("development_vs_independent.csv")
    selected = keyed(select(rows, metric="MAE", stratum="all_strata"), "design", "flow", "slot")
    figure, axes = plt.subplots(2, 2, figsize=(10.2, 6.3), sharey=True)
    figure.subplots_adjust(left=.23, right=.965, top=.82, bottom=.16, hspace=.46, wspace=.20)
    title(figure, "Model performance across spatial evaluations", "Equal-basin mean MAE · matched primary A/A:e observations")
    for i, design in enumerate(("development_spatial_validation", "independent_spatial_evaluation")):
        for j, flow in enumerate(FLOWS):
            ax = axes[i, j]
            records = [selected[(design, flow, slot)] for slot in SLOTS]
            if i == 0:
                d = next(r for r in evidence.development["primary_scores"] if r["design"] == "spatial" and r["flow"] == flow)
                need(all(isclose(float(r["equal_basin_mean"]), d[f"{slot if slot != SLOTS[0] else 'reference'}_MAE_mm_day"],
                                 rel_tol=0, abs_tol=1e-12)
                         for r, slot in zip(records, SLOTS)), "Stage 06 development comparison differs")
            values = [float(r["equal_basin_mean"]) for r in records]
            ax.barh(range(7), values, color=[COLORS[s] for s in SLOTS], height=.65, alpha=.87)
            for y, (val, slot) in enumerate(zip(values, SLOTS)):
                ax.text(val + (.045 if j == 0 else .16), y, f"{val:.3f}", va="center", fontsize=8)
            ax.set_yticks(range(7), [LABELS[s] for s in SLOTS])
            ax.set(ylim=(6.65, -.65), xlim=(0, 2.45 if j == 0 else 14.5))
            ax.set_title(f"{'abcd'[2*i+j]}   {'Development' if i == 0 else 'Independent'} · {FLOWS[flow]}\n"
                         f"{records[0]['contributing_basins']} basins · {int(records[0]['observed_basin_days']):,} basin-days", loc="left")
            ax.set_axisbelow(True)
            ax.grid(axis="x")
            if i == 1:
                ax.set_xlabel("MAE (mm/day)")
    model_legend(figure, loc="lower center", bbox_to_anchor=(.59, .02))
    output_figure(figure, "figure_03_spatial_model_comparison")


def figure_four(evidence):
    primary = keyed(evidence.rows("primary_contrasts.csv"), "flow", "contrast")
    basins = evidence.rows("basin_MAE_contrasts.csv")
    selected = select(basins, population="primary", quality="primary")
    figure = plt.figure(figsize=(10.2, 11.3))
    grid = figure.add_gridspec(3, 2, left=.225, right=.95, bottom=.12, top=.82, hspace=.63,
                              wspace=.15, height_ratios=[.82, 1, 1])
    figure.text(.055, .975, "Paired precipitation-source differences", fontsize=16, fontweight="bold", va="top")
    figure.text(.055, .936, "Independent primary cohort · PARDIG-LR minus Daymet MAE", fontsize=9, va="top")
    figure.text(.055, .907, "Positive differences favor Daymet · 24 basins · 2,000 valid paired draws per pointwise interval",
                fontsize=8.5, va="top")
    ax = figure.add_subplot(grid[0, :])
    ax.set_title("a   Equal-basin differences and 95% pointwise intervals", loc="left")
    ax.axvline(0, color="#667886", linewidth=.8)
    ordered = [(flow, pair) for flow in FLOWS for pair in PAIRS]
    for y, key in enumerate(ordered):
        data = primary[key]
        value, low, high = [float(data[k]) for k in ("point", "ci_2_5", "ci_97_5")]
        ax.errorbar(value, y, xerr=[[value - low], [high - value]], fmt="o" if y % 2 == 0 else "s",
                    color=INK, capsize=3, linewidth=1.3)
        ax.text(2.01, y, f"{value:+.3f} [{low:+.3f}, {high:+.3f}]", va="center", fontsize=8)
    ax.set(ylim=(3.55, -.55), xlim=(-.6, 3.08), xlabel="Δ MAE (mm/day)")
    ax.set_yticks(range(4), [f"{FLOWS[f]} · {PAIRS[p]}" for f, p in ordered])
    limits = {}
    for flow in FLOWS:
        values = [float(r["MAE_difference_mm_day"]) for r in select(selected, flow=flow)]
        pad = (max(values) - min(values)) * .065
        limits[flow] = min(values) - pad, max(values) + pad
    for i, (flow, pair) in enumerate(ordered):
        panel = figure.add_subplot(grid[1 + i // 2, i % 2])
        data = sorted(select(selected, flow=flow, contrast=pair), key=lambda r: (r["stratum"], r["gauge_id"]))
        differences = [float(r["MAE_difference_mm_day"]) for r in data]
        hits = tuple(sum(value < 0 if j == 0 else value > 0 if j == 1 else value == 0
                         for value in differences) for j in range(3))
        need(len(data) == 24 and hits == tuple(int(primary[(flow, pair)][k])
             for k in ("basins_negative", "basins_positive", "basins_equal")), "Basin signs differ")
        y = list(range(len(data)))
        panel.axvline(0, color="#667886", linewidth=.8)
        for loc, val, row in zip(y, differences, data):
            c = STRATUM_COLORS[list(STRATA).index(row["stratum"])]
            panel.plot([0, val], [loc, loc], color=c, alpha=.43, linewidth=.7)
            panel.scatter(val, loc, color=c, s=13, zorder=3)
        panel.set_yticks(y, [row["gauge_id"] for row in data] if i % 2 == 0 else [], fontsize=6.4)
        panel.set(ylim=(23.6, -.6), xlim=limits[flow], xlabel="Basin Δ MAE (mm/day)")
        panel.set_title(f"{'bcde'[i]}   {FLOWS[flow]} · {PAIRS[pair]}\n{hits[0]} negative · {hits[1]} positive · {hits[2]} tied",
                        loc="left", fontsize=9)
        panel.grid(axis="x")
    handles = [Line2D([], [], marker="o", linestyle="none", color=c, label=label)
               for label, c in zip(STRATA.values(), STRATUM_COLORS)]
    figure.legend(handles=handles, loc="lower center", bbox_to_anchor=(.56, .022), ncol=3, fontsize=8, frameon=False)
    output_figure(figure, "figure_04_primary_source_contrasts")


def figure_five(evidence):
    rows = select(evidence.rows("basin_metrics.csv"), population="primary", quality="primary", flow="high_flow")
    totals = select(evidence.rows("seven_configuration_comparison.csv"), population="primary",
                    quality="primary", flow="high_flow", stratum="all_strata")
    totals = keyed(totals, "slot", "metric")
    peaks = select(evidence.rows("peak_event_scores.csv"), quality="primary", score_support="supported")
    need(all(len(select(peaks, slot=slot)) == 1798 for slot in SLOTS), "Event score count differs")
    figure, axes = plt.subplots(1, 3, figsize=(10.8, 5.3), sharey=True)
    figure.subplots_adjust(left=.21, right=.98, top=.78, bottom=.17, wspace=.12)
    title(figure, "High-flow bias and event errors", "Independent primary cohort · 24 basins · 6,709 high-flow days · 1,798 complete events")
    for i, (metric, label) in enumerate((("PBIAS", "High-flow PBIAS (%)"),
                                       ("peak_signed_error_mm_day", "Signed peak error (mm/day)"),
                                       ("peak_timing_abs_days", "Absolute peak timing error (days)"))):
        ax = axes[i]
        for j, slot in enumerate(SLOTS):
            subset = sorted(select(rows, slot=slot), key=lambda r: r["gauge_id"])
            values = [float(r[metric]) for r in subset if r[metric + "_status"] == "defined"]
            aggregate = totals[(slot, metric)]
            need(len(values) == int(aggregate["basins"]) == 24, "Basin metric support differs")
            jitter = [j + ((k % 5) - 2) * .072 for k in range(len(values))]
            ax.scatter(values, jitter, color=COLORS[slot], s=12, alpha=.49, linewidths=0)
            ax.scatter(float(aggregate["equal_basin_mean"]), j, marker="D", s=37, color=COLORS[slot],
                       edgecolor=INK, linewidth=.65, zorder=3)
            if i == 0:
                n = sum(value < 0 for value in values)
                need(n == int(aggregate["negative_basins"]), "High-flow sign count differs")
                ax.text(.975, j - .19, f"{n}/24", transform=ax.get_yaxis_transform(), ha="right", va="center", fontsize=7,
                        bbox={"fc": "white", "ec": "none", "pad": 1})
        ax.set_yticks(range(7), [LABELS[s] for s in SLOTS])
        ax.set(ylim=(6.55, -.55), xlabel=label)
        ax.set_title(["a   Underprediction counts", "b   Peak magnitude", "c   Peak timing"][i], loc="left")
        ax.grid(axis="x")
        if i <= 1:
            ax.axvline(0, color="#667886", linewidth=.8)
        if i == 0:
            ax.set_xscale("symlog", linthresh=35)
            ax.set_xlim(-130, 760)
            ax.set_xticks([-100, 0, 100, 500])
            ax.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}"))
    figure.text(.22, .023, "Dots show basin estimates. Diamonds show archived equal-basin means. PBIAS axis uses symmetric log scaling.",
                fontsize=8, color="#4B5D6B")
    output_figure(figure, "figure_05_high_flow_diagnostics")


def figure_six(evidence):
    windows = {}
    for row in evidence.rows("figure_event_selection.csv"):
        key = tuple(row[k] for k in ("gauge_id", "event_first", "event_last"))
        windows.setdefault(key, []).append(row["selection_rule"])
    need(len(windows) == 6 and sum(map(len, windows.values())) == 7, "Fixed selection differs")
    required = {}
    for gauge, first, last in windows:
        start, end = date.fromisoformat(first), date.fromisoformat(last)
        required[(gauge, first, last)] = [(gauge, (start + timedelta(days=i)).isoformat())
                                           for i in range(1 + (end - start).days)]
    keys = {key for panel in required.values() for key in panel}
    observed = keyed([r for r in read_rows(evidence.stage7("matched_scoring_inventory.csv"))
                      if (r["gauge_id"], r["target_date_label"]) in keys], "gauge_id", "target_date_label")
    predicted = keyed([r for r in read_rows(evidence.path(LOCK))
                       if (r["gauge_id"], r["target_date_label"]) in keys], "gauge_id", "target_date_label")
    need(keys == set(observed) == set(predicted), "Archived event days do not align")
    peak_rows = select(evidence.rows("peak_event_scores.csv"), quality="primary", score_support="supported")
    figure, axes = plt.subplots(3, 2, figsize=(10.2, 8.8))
    figure.subplots_adjust(left=.105, right=.975, top=.80, bottom=.135, wspace=.27, hspace=.63)
    title(figure, "Matched hydrographs for prespecified event windows",
          "Independent primary cohort · six unique windows · all seven frozen configurations")
    for i, ((window, panel_keys), ax) in enumerate(zip(required.items(), axes.flat)):
        gauge, first, last = window
        dates = [date.fromisoformat(key[1]) for key in panel_keys]
        depths = [float(observed[key]["observed_depth_mm_day"]) for key in panel_keys]
        need(all(observed[key]["observation_status"] == "eligible_observed_discharge" for key in panel_keys),
             "Incomplete matched event window")
        ax.plot(dates, depths, color="#14191E", linewidth=1.8, label="Observed", zorder=4)
        matches = keyed(select(peak_rows, gauge_id=gauge, event_first=first, event_last=last), "slot")
        need(len(matches) == len(SLOTS), "Incomplete archived peak records")
        for slot in SLOTS:
            values = [float(predicted[key][slot + "_zero_floor_mm_day"]) for key in panel_keys]
            row = matches[(slot,)]
            need(max(values) == float(row["predicted_peak_mm_day"]) and max(depths) == float(row["observed_peak_mm_day"]),
                 "Plotted event peak values differ from the archived peak record")
            need(dates[values.index(max(values))].isoformat() == row["predicted_peak_date"]
                 and dates[depths.index(max(depths))].isoformat() == row["observed_peak_date"], "Archived peak dates differ")
            ax.plot(dates, values, color=COLORS[slot], linewidth=1.0, linestyle=STYLES[slot], label=LABELS[slot])
        stratum = STRATA[observed[panel_keys[0]]["stratum"]]
        ax.set_title(f"{'abcdef'[i]}   {gauge} · {stratum} · {len(dates)} days", loc="left", fontsize=8.5)
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=5))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
        ax.set(ylim=(0, None), ylabel="Discharge (mm/day)")
        ax.grid(axis="y")
        ax.text(0, -.26, f"{first} to {last}", transform=ax.transAxes, fontsize=7.5)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="lower center", bbox_to_anchor=(.53, .02), ncol=4, frameon=False, fontsize=8)
    output_figure(figure, "figure_06_matched_hydrographs")


def primary_report_tables(evidence):
    evidence.display = "Tables 1–4"
    cfg = evidence.frozen(f"{TRAIN}/final_configuration.json")
    write_table("table_01_datasets_and_cohorts", ["# Table 1. Datasets and cohorts", md_table(
        ["Source", "Pinned product", "Support or coverage", "Role and units"],
        [("CAMELS-US meteorology", "v1.2 basin-mean Daymet, upstream V2", "Weather 1999-01-01 to 2014-12-30",
          "Precipitation (mm/day), Tmin/Tmax (°C), shortwave (W/m²), vapour pressure (Pa)"),
         ("CAMELS-US USGS", "v1.2 daily streamflow and QC", "Target labels 1999-04-01 to 2014-12-31",
          "Discharge supplied in ft³/s, scored as depth (mm/day)"),
         ("CAMELS-US attributes", "v2.0, released physical descriptors", "Fixed within each basin",
          "Mean elevation (m) and mean slope (m/km)"),
         ("WeatherNext precipitation", "PARDIG 1 LR, historical time-series Zarr", "15-min UTC, 0.1° grid, 1999–2023 archive",
          "Rate (m/h), aggregated to basin depth (mm/day)")]),
        md_table(["Population", "Catchments", "Connectivity groups", "Disposition"],
                 [("Development Population A", 27, 27, "Primary development"),
                  ("Development Population B", 21, 21, "Fixed sensitivity within A"),
                  ("Development holds", 3, 3, "Outside primary development"),
                  ("Frozen protected cohort", 25, 25, "24 primary and one held"),
                  ("Independent primary", 24, 24, "Prespecified spatial test"),
                  ("Fixed stricter subset", 15, 15, "Inside independent primary")]),
        "Source notes and rights are in the data acquisition and licensing audit. See Table S1 for the internal roster."])
    xgb = cfg["xgboost"]
    lstm = cfg["lstm"]
    write_table("table_02_configurations", ["# Table 2. Frozen final configurations", md_table(
        ["Slot", "Configuration", "Input representation", "Final settings"],
        [(SLOTS[0], LABELS[SLOTS[0]], "Discharge targets in permitted training cases", "Lower basin-weighted median")] +
        [(slot, LABELS[slot], features, settings)
         for arms, features, settings in [
             (("B1", "B2"), "28 tabular features", f"Ridge penalty {cfg['baseline']['ridge_penalty']}; unpenalized intercept; weighted, training-only scales"),
             (("E1", "E2"), "28 tabular features", f"CPU histogram trees; depth {xgb['parameters']['max_depth']}; {xgb['rounds']} rounds; learning rate {xgb['parameters']['eta']}"),
             (("E3", "E4"), "90 × 5 weather plus two static features", f"64 hidden units; {lstm['parameters']:,} parameters; {lstm['epochs']} epochs; AdamW; CPU training"),
         ] for slot in arms]),
        "All seven slots used 152,431 final development cases. The six model arms used an identity target and basin-balanced case weights. Scores use the prescribed zero floor. Normalization was fit on the training data only where required. See the configuration inventory for the full parameter set and CPU amendments."])
    coverage = evidence.rows("high_flow_support.csv")
    rows = [(f"Development {r['design']}", "A/A:e", r["scored_basins"], "See S2",
             r["scored_days"], r["complete_events_scored"]) for r in evidence.development["primary_scores"]
            if r["flow"] == "all_flow"]
    high = {r["design"]: (r["scored_days"], r["complete_events_scored"]) for r in evidence.development["primary_scores"]
            if r["flow"] == "high_flow"}
    cov_rows = [(label, quality, b, lock, scored, *high[label.removeprefix("Development ")])
                for label, quality, b, lock, scored, _ in rows]
    for label, group in [("Independent primary", coverage), ("Independent stricter", select(coverage, stricter_spatial_subset="True"))]:
        for quality, scores in (
            ("A/A:e", ("reference_days", "primary_high_flow_days", "primary_complete_events")),
            ("A only", ("A_only_days", "A_only_high_flow_days", "A_only_complete_events")),
        ):
            counts = [sum(int(row[x]) for row in group) for x in ("locked_predictor_keys", *scores)]
            cov_rows.append((label, quality, len(group), *counts))
    flow = evidence.report["result"]["observation_flow"]
    need(len(coverage) == 24 and cov_rows[3][-4:] == (138096, 135388, 6709, 1798), "Primary coverage differs")
    write_table("table_03_evaluation_coverage", ["# Table 3. Evaluation coverage", md_table(
        ["Evaluation", "QC mask", "All-flow basins", "Locked keys", "Scored basin-days", "High-flow days", "Complete events"],
        [tuple(f"{v:,}" if isinstance(v, int) else v for v in row) for row in cov_rows]),
        f"Primary independent exclusions were {flow['unmatched_observation_date']:,} unmatched dates and {flow['missing_discharge']:,} missing discharge values. "
        f"Retained observations included {flow['eligible_A']:,} A, {flow['eligible_A:e']:,} A:e and "
        f"{sum(int(r['zero_flow_primary_days']) for r in coverage):,} valid zero-flow days. "
        f"The primary cohort had {sum(int(r['primary_censored_events']) for r in coverage)} censored event. "
        "Development temporal and combined all-flow results included 27 basins and high-flow results included 26. "
        "Temporal and combined observations overlap. Locked keys apply to the independent scoring design."])
    means = keyed(select(evidence.rows("seven_configuration_comparison.csv"), population="primary",
                         quality="primary", stratum="all_strata", metric="MAE"), "flow", "slot")
    contrasts = evidence.rows("primary_contrasts.csv")
    write_table("table_04_independent_performance", ["# Table 4. Independent spatial performance", "## A. Absolute errors", md_table(
        ["Configuration", "All-flow MAE (mm/day)", "High-flow MAE (mm/day)"],
        [(LABELS[s], *(f"{float(means[(f,s)]['equal_basin_mean']):.3f}" for f in FLOWS)) for s in SLOTS]),
        "## B. Primary paired source contrasts", md_table(
            ["Flow", "Configuration", "Δ MAE (mm/day)", "95% pointwise interval", "Basins", "Cases", "− / + / tied", "Valid draws"],
            [(FLOWS[r["flow"]], PAIRS[r["contrast"]], f"{float(r['point']):+.3f}",
              f"[{float(r['ci_2_5']):+.3f}, {float(r['ci_97_5']):+.3f}]", r["scored_basins"],
              f"{int(r['observed_cases']):,}", f"{r['basins_negative']} / {r['basins_positive']} / {r['basins_equal']}",
              r["valid_draws"]) for r in contrasts]),
        "Primary A/A:e, 24 independent basins. Δ is PARDIG-LR minus Daymet. Intervals use paired connectivity-group and synchronous 30-day block resampling."])
    csv_table(PACKAGE / "tables/table_04a_mae.csv", list(means.values()))
    csv_table(PACKAGE / "tables/table_04b_primary_contrasts.csv", contrasts)


def supplementary_tables(evidence, roster):
    evidence.display = "Table S1"
    publication_inputs(evidence)
    csv_table(PACKAGE / "tables/table_s01_catchment_roster.csv", roster)
    restore_table("table_s01_protected_support", evidence.stage7("high_flow_support.csv"))
    evidence.display = "Table S2"
    csv_table(PACKAGE / "tables/table_s02_development_primary_MAE.csv", evidence.development["primary_scores"])
    for name in ("design_summary.csv", "paired_uncertainty.csv", "high_flow_coverage.csv"):
        restore_table(f"table_s02_development_{Path(name).stem}", evidence.development_table(name))
    for folder, digest, tables in (
        ("stage_04_baseline_scores_v1", "62e4dcd8e7d77eb5cbaa11ddb442d04e1054c33f0f920c5e83a1b315ef7afc35", ("design_summary.csv", "paired_uncertainty.csv")),
        ("stage_05_xgboost_scores_v1", "a38b1274c6c0d621a95c13771ec786efaa792784f9d33ec463c77e8e75189a6d", ("model_summary.csv", "paired_uncertainty.csv")),
    ):
        source = f"{TABLES}/{folder}"
        receipt = evidence.json(f"{source}/report.json", digest)
        for name in tables:
            restore_table(f"table_s02_{folder}_{Path(name).stem}",
                          evidence.path(f"{source}/{name}", receipt["tables"][name]["sha256"]))
    for stage, (folder, digest) in enumerate(SENSITIVITY, 1):
        source = f"{TABLES}/stage_04_{folder}_v1"
        receipt = evidence.json(f"{source}/report.json", digest)
        for name in ("design_summary.csv", "paired_uncertainty.csv", "high_flow_coverage.csv", "semi_arid_diagnostics.csv",
                     "evaluation_quality_sensitivity.csv", "quality_inventory.csv", "era_coverage_summary.csv",
                     "precipitation_summary.csv", "weather_history_timing.csv"):
            if name in receipt["tables"]:
                restore_table(f"table_s02_s{stage}_{Path(name).stem}",
                              evidence.path(f"{source}/{name}", receipt["tables"][name]["sha256"]))
    evidence.display = "Table S3"
    for name in ("seven_configuration_comparison.csv", "secondary_contrasts.csv", "basin_metrics.csv", "peak_event_scores.csv"):
        restore_table(f"table_s03_{Path(name).stem}", evidence.stage7(name))
    evidence.display = "Table S4"
    primary_grid = [r for r in evidence.rows("paired_uncertainty_and_sensitivity.csv")
                    if r["metric"] == "MAE" and r["contrast"] in PAIRS]
    need(len(primary_grid) == 32, "Primary sensitivity grid changed")
    csv_table(PACKAGE / "tables/table_s04_primary_sensitivity_grid.csv", primary_grid)
    restore_table("table_s04_support", evidence.stage7("high_flow_support.csv"))
    evidence.display = "Table S5"
    for name in ("hydroclimatic_metrics.csv", "hydroclimatic_paired_descriptives.csv", "independent_failure_diagnostics.csv",
                 "raw_negative_and_clipping.csv", "basin_MAE_contrasts.csv", "event_inventory.csv", "figure_event_selection.csv"):
        restore_table(f"table_s05_{Path(name).stem}", evidence.stage7(name))


def supplemental_figures(evidence):
    evidence.display = "Supplemental figures"
    sources = {f"figure_s01_independent_{name}": evidence.stage7(f"{name}.png")
               for name in ("observed_vs_predicted", "residuals")}
    sources.update({f"figure_s02_development_{Path(relative).name}": evidence.path(relative, digest)
                    for relative, digest in evidence.diagnostics["figures"].items()})
    for relative, digest in sorted(evidence.development["learning_curves"].items()):
        if isinstance(digest, dict):
            digest = digest["sha256"]
        sources[f"figure_s03_learning_curve_{Path(relative).parent.name}.png"] = evidence.path(relative, digest)
    for name, origin in sources.items():
        path = PACKAGE / "figures" / (name if name.endswith(".png") else f"{name}.png")
        shutil.copyfile(origin, path)
        need(sha(path) == sha(origin), f"Supplementary figure differs: {path.name}")


def main():
    for subdir in ("figures", "tables"):
        (PACKAGE / subdir).mkdir(parents=True, exist_ok=True)
    evidence = Evidence()
    evidence.display = "Figure 1"
    roster = figure_one(evidence)
    for number, function in enumerate((figure_two, figure_three, figure_four, figure_five, figure_six), 2):
        evidence.display = f"Figure {number}"
        function(evidence)
    primary_report_tables(evidence)
    supplementary_tables(evidence, roster)
    supplemental_figures(evidence)
    outputs = {str(path.relative_to(PACKAGE)): sha(path)
               for path in sorted(PACKAGE.glob("figures/*")) + sorted(PACKAGE.glob("tables/*"))
               if path.is_file() and path.name != "table_s06_limitations_and_reproducibility.md"}
    (PACKAGE / "display_verification.json").write_text(json.dumps({
        "status": "passed", "scientific_fits": 0, "scientific_predictions_generated": 0,
        "scientific_scores_recomputed": 0, "acquisition_bytes": 0,
        "rendering": {"matplotlib": matplotlib.__version__, "main_png_dpi": 400},
        "inputs_sha256": evidence.sources, "display_inputs": {k: sorted(v) for k, v in evidence.dependencies.items()},
        "outputs_sha256": outputs,
    }, indent=2, sort_keys=True) + "\n")
    print(f"Verified {len(evidence.sources)} inputs and recorded {len(outputs)} figure/table outputs.")


if __name__ == "__main__":
    main()
