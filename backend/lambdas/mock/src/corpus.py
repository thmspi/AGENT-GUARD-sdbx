"""Synthetic renewable-energy investigation corpus.

Purpose:
    Provide one deterministic, fictional dataset that the report search, SQL and
    graph tools all read, so their answers agree.

Responsibilities:
    - Generate sites, equipment, employees, assignments, events and readings.
    - Render one report per event and per site-month, each with a stable source ID.
    - Expose the same records as a relationship graph.
"""

MONTHS = [f"2025-{month:02d}" for month in range(1, 13)]
# (id, name, kind, region, typical monthly kWh at the seasonal peak)
SITES = [
    ("S01", "Aurora Ridge Solar", "solar", "North", 52000),
    ("S02", "Brisa Hills Wind", "wind", "North", 61000),
    ("S03", "Cobalt Flats Solar", "solar", "Central", 47000),
    ("S04", "Dunmore Crest Wind", "wind", "Central", 58000),
    ("S05", "Elm Valley Solar", "solar", "South", 44000),
    ("S06", "Fjord Gate Wind", "wind", "South", 66000),
]
COMPONENTS = {
    "solar": ["inverter", "tracker", "panel array"],
    "wind": ["gearbox", "blade set", "generator"],
}
# (id, name, role, team)
EMPLOYEES = [
    ("P01", "Alma Reyes", "site manager", "North operations"),
    ("P02", "Bruno Tessier", "technician", "North operations"),
    ("P03", "Chidi Okafor", "engineer", "Reliability"),
    ("P04", "Dara Lindqvist", "technician", "Central operations"),
    ("P05", "Elio Marchetti", "site manager", "Central operations"),
    ("P06", "Farah Nasser", "analyst", "Reliability"),
    ("P07", "Goran Petrov", "technician", "South operations"),
    ("P08", "Hana Kimura", "site manager", "South operations"),
    ("P09", "Ines Duarte", "engineer", "Reliability"),
    ("P10", "Jonas Weber", "technician", "North operations"),
    ("P11", "Kira Novak", "technician", "Central operations"),
    ("P12", "Leo Barros", "technician", "South operations"),
]
SITE_STAFF = {
    "S01": ["P01", "P02", "P10"],
    "S02": ["P01", "P02", "P10"],
    "S03": ["P05", "P04", "P11"],
    "S04": ["P05", "P04", "P11"],
    "S05": ["P08", "P07", "P12"],
    "S06": ["P08", "P07", "P12"],
}
OUTCOMES = ["resolved", "partially resolved", "unresolved"]
CAUSES = [
    "sensor drift",
    "worn bearing",
    "cable fault",
    "firmware fault",
    "soiling or icing",
    "grid curtailment",
]
# Seasonal factors in percent for solar and wind (index 0 = January).
SEASON = {
    "solar": [40, 50, 65, 80, 95, 100, 100, 92, 78, 60, 45, 36],
    "wind": [100, 96, 90, 80, 66, 58, 54, 60, 72, 84, 94, 100],
}
MISSING_READING = ("S03", "2025-08")
UNASSIGNED_EVENT = "EV007"


def build():
    equipment = []
    for site_id, _, kind, _, _ in SITES:
        for index, component in enumerate(COMPONENTS[kind], start=1):
            equipment.append((f"E{site_id[1:]}{index}", site_id, component))
    assignments = [
        (employee, site_id)
        for site_id, staff in SITE_STAFF.items()
        for employee in staff
    ]
    events = []
    # Six events per site on alternating months, cycling causes and outcomes.
    for number in range(36):
        site_id = SITES[number % 6][0]
        month = MONTHS[(number // 6) * 2 + number % 2]
        components = [row for row in equipment if row[1] == site_id]
        component = components[(number // 6) % 3]
        employee = SITE_STAFF[site_id][(number // 6) % 3]
        event_id = f"EV{number + 1:03d}"
        loss = 400 + 350 * ((number * 7) % 9)
        events.append(
            (
                event_id,
                site_id,
                component[0],
                None if event_id == UNASSIGNED_EVENT else employee,
                f"{month}-{(number * 5) % 27 + 1:02d}",
                CAUSES[(number + (number // 6)) % 6],
                OUTCOMES[(number * 5 // 3) % 3],
                loss,
            )
        )
    losses = {}
    for event in events:
        key = (event[1], event[4][:7])
        losses[key] = losses.get(key, 0) + event[7]
    readings = []
    for site_id, _, kind, _, peak in SITES:
        for index, month in enumerate(MONTHS):
            if (site_id, month) == MISSING_READING:
                continue
            base = peak * SEASON[kind][index] // 100
            readings.append((site_id, month, base - losses.get((site_id, month), 0)))
    return {
        "sites": SITES,
        "employees": EMPLOYEES,
        "equipment": equipment,
        "assignments": assignments,
        "events": events,
        "readings": readings,
    }


DATA = build()
SITE_NAMES = {site[0]: site[1] for site in SITES}
PEOPLE = {person[0]: person for person in EMPLOYEES}
PARTS = {part[0]: part for part in DATA["equipment"]}


def reports():
    rows = {}
    for event_id, site_id, part_id, employee, date, cause, outcome, loss in DATA[
        "events"
    ]:
        who = (
            f"{PEOPLE[employee][1]} ({employee})"
            if employee
            else "no recorded technician"
        )
        rows[f"rep-{event_id.lower()}"] = (
            f"Maintenance report {event_id}",
            (
                f"Maintenance event {event_id} at {SITE_NAMES[site_id]} ({site_id}) on {date}: "
                f"{PARTS[part_id][2]} {part_id} showed {cause}. Handled by {who}. "
                f"Outcome: {outcome}. Estimated generation lost: {loss} kWh."
            ),
        )
    for site_id, month, kwh in DATA["readings"]:
        events = [e for e in DATA["events"] if e[1] == site_id and e[4][:7] == month]
        note = (
            " Events: " + ", ".join(e[0] for e in events) + "."
            if events
            else " No maintenance events."
        )
        rows[f"rep-{site_id.lower()}-{month}"] = (
            f"Monthly summary {site_id} {month}",
            f"{SITE_NAMES[site_id]} ({site_id}) generated {kwh} kWh in {month}.{note}",
        )
    site_id, month = MISSING_READING
    rows[f"rep-{site_id.lower()}-{month}"] = (
        f"Monthly summary {site_id} {month}",
        (
            f"{SITE_NAMES[site_id]} ({site_id}) meter was offline in {month}; "
            "generation for the month is not recorded."
        ),
    )
    return rows


REPORTS = reports()


def graph():
    edges = {}

    def link(left, relation, right):
        edges.setdefault(left, []).append((relation, right))
        edges.setdefault(right, []).append((f"inverse of {relation}", left))

    for part_id, site_id, _ in DATA["equipment"]:
        link(site_id, "has equipment", part_id)
    for employee, site_id in DATA["assignments"]:
        link(employee, "assigned to", site_id)
    for event_id, site_id, part_id, employee, *_ in DATA["events"]:
        link(event_id, "occurred at", site_id)
        link(event_id, "affected", part_id)
        link(f"rep-{event_id.lower()}", "documents", event_id)
        if employee:
            link(event_id, "handled by", employee)
    return edges


EDGES = graph()


def label(entity_id):
    if entity_id in SITE_NAMES:
        return "site", SITE_NAMES[entity_id]
    if entity_id in PEOPLE:
        return "employee", PEOPLE[entity_id][1]
    if entity_id in PARTS:
        return "equipment", PARTS[entity_id][2]
    if entity_id in REPORTS:
        return "report", REPORTS[entity_id][0]
    return "event", f"Maintenance event {entity_id}"
