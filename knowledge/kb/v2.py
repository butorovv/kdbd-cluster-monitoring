"""Read offline group-rbi2-v1 results and prepare production facts."""
from datetime import datetime, timedelta
import json
from pathlib import Path

from .engine import catalog, forward_chain, load

VERSION = "group-rbi2-v1"
QUESTIONS = ("Q11", "Q12", "Q13", "Q14")
STEP = timedelta(seconds=10)
STATES = {"positive", "negative", "unknown"}
CHANNELS = ("gpu_total_W", "cpu_total_W", "psu_ac_total_W", "gpu_mean_C", "cpu_mean_C")


def instant(value):
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None or result.microsecond or result.second % 10:
        raise ValueError(f"Метка вне 10-секундной сетки с часовым поясом: {value}")
    return result


def rows(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def tick_key(row):
    return row["group"], instant(row["timestamp"])


def index(records, key):
    items = {}
    for row in records:
        identifier = key(row)
        if identifier in items:
            raise ValueError(f"Повтор записи V2: {identifier}")
        items[identifier] = row
    return items


def r_witness(raw):
    if not raw or raw["r"]["state"] != "positive":
        return None
    r = raw["r"]
    channel = r["channel"]
    direction = r["direction"]
    hosts = sorted({item["hostname"]
                    for key in ("defining_pair", "witnesses")
                    for item in r.get(key) or []
                    if (item["channel"], item["direction"]) == (channel, direction)})
    if 0 <= channel < len(CHANNELS) and direction in (-1, 1) and len(hosts) >= 2:
        return {"timestamp": raw["timestamp"], "channel": channel, "metric": CHANNELS[channel],
                "direction": direction, "hosts": hosts}
    return None


def project_raw(raw):
    return {"timestamp": raw["timestamp"], "group": raw["group"],
            "r": raw["r"], "b": raw["b"], "complete_hosts": raw["complete_hosts"],
            "missing_hosts": raw["missing_hosts"]}


def tick_facts(raw, temporal, witness, event_id):
    current = {"r": raw["r"]["state"], "b": raw["b"]["state"],
               "i2": temporal["local_i2"]["state"]}
    active = {name: temporal[name]["state"] for name in ("r", "b", "i2")}
    if not set((*current.values(), *active.values(), temporal["vote"])) <= STATES:
        raise ValueError("Неизвестное состояние критерия V2")
    return {
        **active, "vote": temporal["vote"], "group": raw["group"],
        "timestamp": raw["timestamp"], "delta_seconds": temporal["delta_seconds"],
        "event_id": event_id, "raw_states": current, "raw_incomplete": "unknown" in current.values(),
        "raw_reasons": {name: row.get("reason") for name, row in
                        (("r", raw["r"]), ("b", raw["b"]), ("i2", temporal["local_i2"]))},
        "complete_hosts": raw["complete_hosts"], "missing_hosts": raw["missing_hosts"],
        "local_i2": temporal["local_i2"], "active_votes": temporal["active_votes"],
        "raw_r_witness": r_witness(raw),
        "first_evidence": temporal["first_evidence"],
        "witness_times": {name: temporal[name]["witness_time"] for name in active},
        "has_past_witness": any(
            occurrence["witness_time"] and instant(occurrence["witness_time"]) < instant(raw["timestamp"])
            for occurrence in (temporal[name] for name in active)
        ),
        "r_witness": witness, "r_witness_available": witness is not None,
    }


def event_facts(event):
    start, last, closed = (instant(event[key]) for key in ("detected", "last_positive", "closed"))
    end = last + STEP
    ticks = event["positive_ticks"]
    duration = event["duration_seconds"]
    if start > last or end > closed or end - start != ticks * STEP or end - start != timedelta(seconds=duration):
        raise ValueError(f"Несогласованные границы события {event['id']}")
    return {
        "has_event": True, "group": event["group"], "event_id": event["id"], "run_id": event["run_id"],
        "delta_seconds": event["delta_seconds"], "detected": event["detected"],
        "last_positive": event["last_positive"], "closed": event["closed"],
        "positive_end_exclusive": end.isoformat(), "duration_seconds": duration, "positive_ticks": ticks,
        "step_seconds": int(STEP.total_seconds()), "single_tick": ticks == 1,
        "first_evidence": event["first_evidence"], "closure_reason": event["closure_reason"],
        "right_censored_by_missing": event["right_censored_by_missing"],
        "right_censored_by_window": event["right_censored_by_window"],
        "left_censored_by_window": event["left_censored_by_window"],
    }


def overlapping_pairs(events):
    """Yield intersections of positive spans from different groups in one run."""
    active = []
    for event in sorted(events, key=lambda item: instant(item["detected"])):
        start = instant(event["detected"])
        end = instant(event["positive_end_exclusive"])
        active = [(other_end, other) for other_end, other in active if other_end > start]
        for other_end, other in active:
            if (event["run_id"], event["delta_seconds"]) != (other["run_id"], other["delta_seconds"]):
                continue
            if event["group"] == other["group"]:
                continue
            yield {"intervals_overlap": True, "run_id": event["run_id"],
                   "delta_seconds": event["delta_seconds"], "groups": [other["group"], event["group"]],
                   "event_ids": [other["event_id"], event["event_id"]],
                   "tick_classes": [other["tick_class"], event["tick_class"]],
                   "start": start.isoformat(), "end_exclusive": min(end, other_end).isoformat()}
        active.append((end, event))


def evaluate_v2(directory, questions):
    directory = Path(directory)
    rules = load("v2_rules.json")
    entries = catalog()
    messages = {rule["id"]: rule["message"] for rule in rules if "message" in rule}
    explanations_by_fact = {rule["derive"]: rule["message"] for rule in rules if "message" in rule}

    def infer(facts):
        memory, trace = forward_chain(rules, facts)
        for step in trace:
            step["knowledge"] = [entries[key] for key in step["knowledge_ids"]]
            if step["rule_id"] in messages:
                step["message"] = messages[step["rule_id"]]
        return memory, {"input_facts": facts, "trace": trace}

    answers = {question: [] for question in questions}
    if {"Q11", "Q12"} & answers.keys():
        raw = index((project_raw(row) for row in rows(directory / "raw.ndjson")), tick_key)
        evidence = {}
        for row in rows(directory / "evidence.ndjson"):
            key = tick_key(row["temporal"])
            if row["version"] != VERSION or key in evidence:
                raise ValueError(f"Повтор evidence или несовместимая версия: {key}")
            if raw.get(key) != project_raw(row["raw"]):
                raise ValueError(f"Evidence отличается от raw: {key}")
            evidence[key] = {name: row[name] for name in ("event_id", "run_id", "temporal")}
        temporal = index(rows(directory / "temporal.ndjson"), tick_key)
        if not temporal.keys() <= raw.keys() or not evidence.keys() <= temporal.keys():
            raise ValueError("Файлы raw, temporal и evidence не согласованы по группе и такту")
        for key, tick in temporal.items():
            evidence_row = evidence.get(key)
            if (evidence_row is not None) != (tick["vote"] == "positive"):
                raise ValueError(f"Evidence должно соответствовать положительному решению: {key}")
            if evidence_row and tick != evidence_row["temporal"]:
                raise ValueError(f"Evidence отличается от temporal: {key}")
            witness_time = tick["r"]["witness_time"]
            witness = r_witness(raw.get((key[0], instant(witness_time)))) if witness_time else None
            facts = tick_facts(raw[key], tick, witness, evidence_row["event_id"] if evidence_row else None)
            if evidence_row:
                facts["run_id"] = evidence_row["run_id"]
            memory, explanation = infer(facts)
            if "Q11" in answers:
                answers["Q11"].append({"answer": {name: explanations_by_fact.get(name, memory[name]) for name in
                    ("vote", "raw_states", "r", "b", "i2", "assessment", "rb", "ri2", "bi2",
                     "raw_coverage", "temporal_carry") if name in memory}, "explanation": explanation})
            if "Q12" in answers and tick["vote"] == "positive":
                answers["Q12"].append({"answer": {"localization": memory.get("r_witness") if "action" in memory else None,
                                                  "action": memory.get("action"),
                                                  "local_positive_hosts": tick["local_i2"]["positive_hosts"],
                                                  "local_available": tick["local_i2"]["available"]},
                                       "explanation": explanation})
    if {"Q13", "Q14"} & answers.keys():
        classified = []
        explanations = {}
        events = index(rows(directory / "events.ndjson"), lambda row: (row["run_id"], row["id"]))
        for event in events.values():
            if event["version"] != VERSION:
                raise ValueError("Ожидается событие версии group-rbi2-v1")
            facts = event_facts(event)
            memory, explanation = infer(facts)
            classified.append(memory)
            explanations[(facts["run_id"], facts["event_id"])] = explanation
            if "Q13" in answers:
                answers["Q13"].append({"answer": {**facts, "tick_class": memory["tick_class"]},
                                       "explanation": explanation})
        if "Q14" in answers:
            for overlap in overlapping_pairs(classified):
                memory, explanation = infer(overlap)
                explanation["events"] = [explanations[(overlap["run_id"], event_id)]
                                         for event_id in overlap["event_ids"]]
                answers["Q14"].append({"answer": {**overlap, "message": memory["simultaneous"]},
                                       "explanation": explanation})
    return [{"question": question, "source": str(directory), "contract": VERSION,
             "results": answers[question]} for question in questions]
