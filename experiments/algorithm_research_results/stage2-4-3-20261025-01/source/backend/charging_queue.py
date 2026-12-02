def earliest_charging_start(
    ready_at: float,
    charge_seconds: float,
    reservations: list[tuple[float, float]],
    charging_slots: int,
) -> float:
    """计算最早可用的充电开始时间，不修改已有预约。"""
    if charging_slots < 1:
        raise ValueError("充电位数量必须大于0")
    if charge_seconds <= 0:
        return ready_at

    # 过滤没有实际占用时间的预约。
    intervals = [
        (start, end)
        for start, end in reservations
        if end > start
    ]
    # 最早可行时刻只能是 ready_at 或某次充电结束时。
    candidates = sorted(
        {ready_at} |
        {end for _, end in intervals if end >= ready_at}
    )
    for candidate in candidates:
        finish = candidate + charge_seconds
        events = []
        for start, end in intervals:
            if start < finish and end > candidate:
                events.append((max(start, candidate), 1))
                events.append((min(end, finish), -1))

        occupied = 0
        # 使用 [start, end) 区间；同一时刻先释放，再占用。
        for _, change in sorted(events):
            occupied += change
            if occupied >= charging_slots:
                break
        else:
            return candidate

    raise RuntimeError("未找到可用充电时段")


def station_charging_reservations(
    jobs: list[dict],
    drones: list[dict],
    station_id: str,
) -> list[tuple[float, float]]:
    """提取指定站点已有任务的充电预约，不修改原数据。"""
    drone_stations = {
        drone["id"]: drone.get("station_id")
        for drone in drones
    }
    reservations = []
    for job in jobs:
        # 只统计属于指定站点的无人机
        if drone_stations.get(job["drone_id"]) != station_id:
            continue
        charge_seconds = job.get("charge_seconds", 0)
        # 没有充电需求，不占用充电位
        if charge_seconds <= 0:
            continue
        start = job["charge_start"]
        end = start + charge_seconds
        reservations.append((start, end))
    return sorted(reservations)
