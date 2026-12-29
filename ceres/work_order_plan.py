"""Read-only material plans. Nothing produced here authorizes a transaction."""

import math
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING

from fides_land.ops import is_blueprint_symbol

from .building_broadcast import _work_order_costs, build_building_preview, build_work_order_preview, building_dec_funding, material_funding
from .harvest import parse_utc
from .land199_buildings import STATIC_BY_NAME, building_identity, building_projection

MAX_STEPS = 100
MAX_ORDER_QTY = 100_000


SLOT_STATUSES = {2, 3}  # running and waiting; a finished order that waits for a claim (status 1) takes no slot


def _producers(report):
    for plot in report["plots"]:
        facts = plot.get("facts") or {}
        name, level = building_identity(facts)
        if not name or not level or facts.get("is_construction") or not facts.get("region") or facts.get("plot_id") is None:
            continue
        try:
            building = building_projection(name, level, facts["terrain"], [])
        except (KeyError, ValueError):
            continue
        specialties = facts.get("building_specializations") or []
        for symbol in building["order_recipes"]:
            if STATIC_BY_NAME.get(name, {}).get("can_specialize") and symbol not in specialties:
                continue
            effort = building["order_recipes"][symbol]["pp_required"] * (1 - building["discount"])
            yield symbol, plot, name, level, building["queue_slots"], effort


def _allocate(needed, options, parallel):
    """Choose whole gross quantities; minimize when the complete net target is ready."""
    singles = []
    for candidate, start, seconds, factor in options:
        quantity = int((needed / factor).to_integral_value(rounding=ROUND_CEILING))
        if quantity <= MAX_ORDER_QTY:
            singles.append((start + quantity * seconds, [(candidate, quantity)]))
    single = min(singles, key=lambda item: item[0]) if singles else None
    if not parallel or len(options) < 2:
        return single[1] if single else None

    def capacities(deadline):
        return [min(MAX_ORDER_QTY, max(0, math.floor((deadline - start) / seconds + 1e-8)))
                for _, start, seconds, _ in options]

    def covers(quantities):
        return sum(quantity * option[3] for quantity, option in zip(quantities, options)) >= needed

    lower = min(start for _, start, _, _ in options)
    upper = single[0] if single else max(start + MAX_ORDER_QTY * seconds for _, start, seconds, _ in options)
    if not covers(capacities(upper)):
        return single[1] if single else None
    for _ in range(50):
        middle = (lower + upper) / 2
        if covers(capacities(middle)):
            upper = middle
        else:
            lower = middle
    if single and single[0] - upper < 1:
        return single[1]
    allocation = []
    for quantity, (candidate, _, _, factor) in zip(capacities(upper), options):
        quantity = min(quantity, int((needed / factor).to_integral_value(rounding=ROUND_CEILING)))
        if quantity > 0:
            allocation.append((candidate, quantity))
            needed -= quantity * factor
        if needed <= 0:
            break
    return allocation if needed <= 0 else (single[1] if single else None)


def _goal_cost(report, plot, account, kind, body):
    uid = plot["deed_uid"]
    if kind == "order":
        preview = build_work_order_preview(report, uid, account=account, action="place", body=body)
        return preview["source_region_uid"], preview["order_cost"], False
    preview = build_building_preview(report, uid, account=account, cost_only=True,
        **{key: body.get(key) for key in ("bldg_type", "target_level", "bib", "time_crystals", "specialization") if key in body})
    costs = list(preview["construction_cost"])
    for symbol, amount in (("BIB", preview["box_cost"]), ("TC", preview["construction_time_crystals"])):
        if amount:
            costs.append({"type": "PB", "symbol": symbol, "qty": amount})
    try:
        # The charge is already in construction_cost; add only the stake top-up.
        top_up = building_dec_funding(plot.get("staking_facts") or {}, 0, [])["top_up"]
    except ValueError:
        top_up = None
    if top_up:
        costs.append({"type": "PB", "symbol": "DEC", "qty": top_up})
    return preview["region_uid"], costs, top_up is None


def plan_work_orders(report, deed_uid, account, kind, body, regional, wallet_balance, active_orders,
                    *, rates=None, queues=None, parallel=False, now=None):
    plot = next((p for p in report["plots"] if p.get("deed_uid") == deed_uid), None)
    if not plot or kind not in {"order", "build"}:
        raise ValueError("Choose a work order or building goal on one of your plots.")
    region, costs, unknown_dec_stake = _goal_cost(report, plot, account, kind, body)
    if not region:
        raise ValueError("The goal's source region is unavailable.")
    producers = list(_producers(report))
    plots_by_id = {p["facts"]["plot_id"]: p
                   for p in report["plots"] if (p.get("facts") or {}).get("plot_id") is not None}
    occupied = Counter(order["plot_id"] for order in active_orders if order.get("status") in SLOT_STATUSES)
    now = now or datetime.now(timezone.utc)
    ready_at = {}
    plot_queues = {}
    planned_slots = {}
    rates = rates or {}
    claim_times = {}
    for order in active_orders:
        if order.get("status") not in {1, 2, 3} or order.get("player_quantity") is None:
            continue
        key = (order.get("destination_region_uid"), order.get("item_symbol"))
        finish = parse_utc(order.get("end_date"))
        delay = 0 if order["status"] == 1 else max(0, (finish - now).total_seconds()) if finish else None
        claim_times.setdefault(key, []).append([Decimal(str(order["player_quantity"])), delay, order])
    for lots in claim_times.values():
        lots.sort(key=lambda lot: lot[1] if lot[1] is not None else math.inf)
    steps = []
    stock = {}

    def add_step(step):
        if len(steps) >= MAX_STEPS:
            raise ValueError("This goal needs more than 100 steps. Plan a smaller quantity first.")
        steps.append(step)

    def inputs(items, trail, requirements):
        enough = True
        times = [0]
        for item in items:
            key = item["type"], item["symbol"]
            needed = Decimal(str(item["qty"]))
            if not needed:
                continue
            requirement = requirements.setdefault(key, {"symbol": key[1], "required": 0.0, "covered": 0.0,
                                                         "producing": 0.0, "queued": 0.0, "claimable": 0.0})
            requirement["required"] += float(needed)
            if key not in stock:
                balance = wallet_balance(key[1]) if key[0] == "PB" else regional.get(key[1], 0) if regional is not None else None
                stock[key] = None if balance is None else Decimal(str(balance))
            amount = stock[key]
            if amount is None:
                requirement["unknown"] = True
                add_step({"kind": "balance", "symbol": key[1], "needed": float(needed), "source": "wallet" if key[0] == "PB" else region})
                enough = False
                times.append(None)
                continue
            used = min(needed, amount)
            requirement["covered"] += float(used)
            stock[key] -= used
            missing = needed - used
            if not missing:
                continue
            enough = False
            blueprint = key[0] == "PB" and is_blueprint_symbol(key[1])
            if key[0] == "LR" or blueprint:
                claim_key = (None if blueprint else region), key[1]
                output_source = "wallet" if blueprint else region
                waiting = Decimal(0)
                arrivals = []
                for lot in claim_times.get(claim_key, []):
                    amount = min(lot[0], missing)
                    if amount > 0:
                        times.append(lot[1])
                        lot[0] -= amount
                        missing -= amount
                        waiting += amount
                        order = lot[2]
                        progress = {1: "claimable", 2: "producing", 3: "queued"}[order["status"]]
                        requirement[progress] += float(amount)
                        producer = plots_by_id.get(order.get("plot_id"), {})
                        arrival = {"plot": (producer.get("facts") or {}).get("plot") or producer.get("plot"),
                                   "quantity": float(amount),
                                   "eta_seconds": math.ceil(lot[1]) if lot[1] is not None else None,
                                   "status": order["status"], "start_date": order.get("start_date"),
                                   "end_date": order.get("end_date")}
                        if producer.get("deed_uid"):
                            arrival["deed_uid"] = producer["deed_uid"]
                        if order.get("work_order_id") is not None:
                            arrival["order_id"] = order["work_order_id"]
                        arrivals.append(arrival)
                    if not missing:
                        break
                if waiting:
                    add_step({"kind": "claim", "symbol": key[1], "needed": float(waiting), "source": output_source, "arrivals": arrivals})
                if missing and key not in trail:
                    times.append(prepare(key, missing, trail))
                elif missing:
                    add_step({"kind": "acquire", "symbol": key[1], "needed": float(missing), "source": output_source})
                    times.append(None)
            else:
                add_step({"kind": "acquire", "symbol": key[1], "needed": float(missing), "source": "wallet"})
                times.append(None)
        return enough, None if None in times else max(times)

    def read_queues(choices):
        if queues is not None:
            queue_ids = {p[1]["facts"]["plot_id"] for p in choices
                         if rates.get(p[1]["deed_uid"], 0) > 0 and p[1]["facts"]["plot_id"] not in ready_at}
            live_queues = queues(queue_ids) if queue_ids else {}
            for plot_id, queue in live_queues.items():
                if queue is None:
                    ready_at[plot_id] = None
                    continue
                plot_queues[plot_id] = [order for order in queue if order.get("status") in SLOT_STATUSES]
                occupied[plot_id] = len(plot_queues[plot_id])
                finishes = [parse_utc(order.get("end_date")) for order in queue if order.get("status") in {2, 3}]
                ready_at[plot_id] = None if None in finishes else max([0] + [(end - now).total_seconds() for end in finishes])

    def prepare(key, needed, trail):
        blueprint = key[0] == "PB" and is_blueprint_symbol(key[1])
        output_source = "wallet" if blueprint else region
        choices = [p for p in producers if p[0] == key[1]]
        if not choices:
            add_step({"kind": "acquire", "symbol": key[1], "needed": float(needed), "source": output_source,
                      "reason": "no_producer"})
            return None

        def net_factor(candidate):
            return Decimal("0.9" if blueprint or candidate[1]["facts"]["region"] == region else "0.85")

        read_queues(choices)
        options = []
        for candidate in choices:
            _, producer, _, _, limit, effort = candidate
            plot_id = producer["facts"]["plot_id"]
            rate = rates.get(producer["deed_uid"], 0)
            free = ready_at.get(plot_id)
            room = limit - occupied[plot_id]
            if free is not None and room > 0 and rate > 0 and effort > 0:
                options.append((candidate, free, effort * 3600 / rate, net_factor(candidate)))
        options.sort(key=lambda item: (item[1] + item[2] / float(item[3]), item[0][1]["deed_uid"]))
        if blueprint:
            # One blueprint order uses the same hundredths-of-gross target as Place Order.
            qty = float(max(Decimal(1), (needed / Decimal("0.9")).quantize(Decimal("0.01"), rounding=ROUND_CEILING)))
            if qty > MAX_ORDER_QTY:
                raise ValueError("This blueprint goal exceeds the maximum order quantity.")
            fastest = min(options, key=lambda option: option[1] + qty * option[2])[0] if options else choices[0]
            allocation = [(fastest, qty)]
        else:
            allocation = _allocate(needed, options, parallel)
        if not allocation:
            candidate = min(choices, key=lambda p: (
                occupied[p[1]["facts"]["plot_id"]] >= p[4], p[1]["facts"]["region"] != region, -p[3], p[1]["deed_uid"]))
            quantity = int((needed / net_factor(candidate)).to_integral_value(rounding=ROUND_CEILING))
            if quantity > MAX_ORDER_QTY * (MAX_STEPS - len(steps)):
                raise ValueError("This goal needs more than 100 steps. Plan a smaller quantity first.")
            allocation = [(candidate, min(MAX_ORDER_QTY, quantity - offset)) for offset in range(0, quantity, MAX_ORDER_QTY)]
        times = []
        for candidate, qty in allocation:
            _, producer, name, level, limit, effort = candidate
            facts = producer["facts"]
            order = {"symbol": key[1], "qty": qty, "source_region_uid": region}
            if not blueprint:
                order["dest_region_uid"] = region
            before_inputs = len(steps)
            requirements = {}
            ready, input_time = inputs(_work_order_costs(name, level, facts, producer.get("staking_facts") or {}, order), {*trail, key}, requirements)
            plot_id = facts["plot_id"]
            used_slots = occupied[plot_id]
            room = used_slots < limit
            occupied[plot_id] += 1
            free = ready_at.get(plot_id)
            rate = rates.get(producer["deed_uid"], 0)
            production = qty * effort * 3600 / rate if rate > 0 and effort > 0 else None
            start = max(free, input_time) if room and free is not None and input_time is not None else None
            finish = start + production if start is not None and production is not None else None
            ready_at[plot_id] = finish
            times.append(finish)
            step = {"kind": "order", "deed_uid": producer["deed_uid"], "plot": facts.get("plot") or producer.get("plot"),
                    "building": name, "body": order, "needed": float(Decimal(str(qty)) * net_factor(candidate)), "ready": ready and room,
                    "queue_full": not room, "queue_limit": limit,
                    "producer_count": len(choices), "timed_producer_count": len(options),
                    "queue_known": plot_id in plot_queues, "production_rate_known": rate > 0}
            if not ready:
                step["input_steps"] = list(range(before_inputs, len(steps)))
                step["inputs_ready_seconds"] = math.ceil(input_time) if input_time is not None else None
                step["requirements"] = list(requirements.values())
            if not room or (free is not None and free > 0):
                blockers = plot_queues.get(plot_id)
                if blockers is None:
                    blockers = [item for item in active_orders if item.get("plot_id") == plot_id and item.get("status") in SLOT_STATUSES]
                step["queue_orders"] = [{"id": item.get("work_order_id"), "symbol": item.get("item_symbol"),
                                          "quantity": item.get("total_quantity"), "status": item["status"],
                                          "end_date": item.get("end_date")} for item in blockers]
                if plot_id in planned_slots:
                    step["queue_steps"] = planned_slots[plot_id].copy()
            if production is not None:
                step["production_seconds"] = math.ceil(production)
            if start:
                step["start_wait_seconds"] = math.ceil(start)
                step["start_wait_for"] = "building" if free > input_time else "inputs" if input_time > free else "both"
            if finish is not None:
                step["eta_seconds"] = math.ceil(finish)
            if room:
                planned_slots.setdefault(plot_id, []).append(len(steps))
            add_step(step)
        return None if None in times else max(times)

    requirements = {}
    ready, eta = inputs(costs, set(), requirements)
    if unknown_dec_stake:
        add_step({"kind": "balance", "symbol": "DEC", "needed": None, "source": "wallet"})
    funding = material_funding(costs, wallet_balance, regional) if costs else []
    plan = {"region": region, "steps": steps, "funded": ready and not unknown_dec_stake, "funding": funding,
            "eta_seconds": math.ceil(eta) if eta is not None and not unknown_dec_stake else None}
    if not ready:
        plan["requirements"] = list(requirements.values())
    if kind == "order" and not ready and eta is not None and rates.get(deed_uid, 0) > 0:
        goal = next((candidate for candidate in producers if candidate[0] == body["symbol"]
                     and candidate[1]["deed_uid"] == deed_uid), None)
        if goal:
            read_queues([goal])
            plot_id = plot["facts"]["plot_id"]
            free = ready_at.get(plot_id)
            if free is not None and occupied[plot_id] < goal[4]:
                plan["goal_finish_seconds"] = math.ceil(max(free, eta) + float(body["qty"]) * goal[5] * 3600 / rates[deed_uid])
    return plan
