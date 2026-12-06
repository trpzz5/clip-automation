"""Pick the best moments of a video that fit the campaign's length rules."""
from __future__ import annotations

import json
import os

from .rules import Rules


def _snap(t: float, cues, prefer: str) -> float:
    """Move a cut point to the nearest subtitle cue boundary so sentences aren't chopped."""
    if not cues:
        return t
    points = [c[0] for c in cues] if prefer == "start" else [c[1] for c in cues]
    best = min(points, key=lambda p: abs(p - t))
    return best if abs(best - t) <= 4 else t


TARGET_SECONDS = 30   # set from config `target_seconds`; short reels get watched to the end more often


def target_length(rules: Rules) -> float:
    # Aim for TARGET_SECONDS, always inside the campaign's allowed length (2 s left for the cold open).
    return float(min(max(TARGET_SECONDS, rules.min_seconds + 1), rules.max_seconds - 3))


def from_heatmap(info: dict, rules: Rules, cues, count: int) -> list[tuple[float, float]]:
    heat = info.get("heatmap") or []
    dur = float(info.get("duration") or 0)
    L = target_length(rules)
    if not heat or dur < rules.min_seconds:
        return []
    step = 2.0
    def score(s: float) -> float:
        e = s + L
        tot = 0.0
        for h in heat:
            ov = max(0.0, min(e, h["end_time"]) - max(s, h["start_time"]))
            tot += ov * h["value"]
        return tot / L
    starts = [i * step for i in range(int(max(0, dur - L) / step) + 1)]
    # Skip the first 20s (intros) when the video is long enough.
    if dur > 300:
        starts = [s for s in starts if s >= 20]
    ranked = sorted(starts, key=score, reverse=True)
    picks: list[tuple[float, float]] = []
    for s in ranked:
        if len(picks) >= count:
            break
        if all(abs(s - p[0]) > L for p in picks):
            picks.append((s, s + L))
    return [_finalize(s, e, rules, cues, dur) for s, e in picks]


def _finalize(s, e, rules, cues, dur):
    s2 = _snap(s, cues, "start")
    e2 = _snap(e, cues, "end")
    if not (rules.min_seconds <= e2 - s2 <= rules.max_seconds):
        s2, e2 = s, e
    return (max(0.0, s2), min(dur, e2))


def from_claude(info: dict, rules: Rules, cues, count: int, model: str) -> list[tuple[float, float]]:
    import anthropic

    lines = "\n".join(f"[{c[0]:.1f}-{c[1]:.1f}] {c[2]}" for c in cues)[:150_000]
    prompt = (
        f"Video title: {info.get('title')}\nTranscript with second timestamps:\n{lines}\n\n"
        f"Pick the {count} most engaging, self-contained moments for short-form vertical clips. "
        f"Each must be between {rules.min_seconds} and {rules.max_seconds} seconds, start at the beginning of a "
        f"sentence with a strong hook, and end on a complete thought. Avoid sponsor reads and intros."
        + (f" Avoid moments containing: {', '.join(rules.banned_words)}." if rules.banned_words else "")
        + ' Reply with only JSON: [{"start": float, "end": float, "hook": "short caption hook"}]'
    )
    client = anthropic.Anthropic()
    msg = client.messages.create(model=model, max_tokens=1500, messages=[{"role": "user", "content": prompt}])
    raw = msg.content[0].text
    items = json.loads(raw[raw.find("["): raw.rfind("]") + 1])
    out = []
    for it in items:
        s, e = float(it["start"]), float(it["end"])
        if rules.min_seconds <= e - s <= rules.max_seconds:
            out.append((s, e))
    return out[:count]


def evenly(info: dict, rules: Rules, cues, count: int) -> list[tuple[float, float]]:
    dur = float(info.get("duration") or 0)
    L = target_length(rules)
    if dur < rules.min_seconds:
        return []
    if dur <= L:
        return [(0.0, dur)] if dur <= rules.max_seconds else []
    gap = (dur - L) / (count + 1)
    return [_finalize(gap * (i + 1), gap * (i + 1) + L, rules, cues, dur) for i in range(count)]


def _inside(p, windows) -> bool:
    return any(p[0] >= a - 0.5 and p[1] <= b + 0.5 for a, b in windows)


def evenly_in_windows(windows, rules: Rules, count: int) -> list[tuple[float, float]]:
    L = target_length(rules)
    usable = [(a, b) for a, b in windows if b - a >= rules.min_seconds]
    total = sum(b - a for a, b in usable)
    out = []
    for a, b in usable:
        n = max(1, round(count * (b - a) / total)) if total else 0
        span = b - a
        if span <= L:
            if span <= rules.max_seconds:
                out.append((a, b))
            continue
        gap = (span - L) / (n + 1)
        out += [(a + gap * (i + 1), a + gap * (i + 1) + L) for i in range(n)]
    return out[:count]


def pick(info: dict, rules: Rules, cues, count: int, model: str, windows=None) -> list[tuple[float, float]]:
    """windows: optional [(start, end)] where the campaign's game is on screen; picks stay inside them."""
    if windows is not None and not windows:
        return []
    def ok(ps):
        return [p for p in ps if windows is None or _inside(p, windows)]
    if cues and os.environ.get("ANTHROPIC_API_KEY"):
        try:
            picks = ok(from_claude(info, rules, cues, count * 2, model))[:count]
            if picks:
                return picks
        except Exception as e:
            print(f"  [picker] Claude pick failed ({e}); falling back")
    picks = ok(from_heatmap(info, rules, cues, count * 4))[:count]
    if picks:
        return picks
    if windows is not None:
        return [_finalize(s, e, rules, cues, float(info.get("duration") or e)) for s, e in
                evenly_in_windows(windows, rules, count)]
    return evenly(info, rules, cues, count)
