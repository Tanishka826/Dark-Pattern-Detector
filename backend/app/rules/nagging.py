from app.rules.base import Rule
from app.rules.config import RuleConfig
from app.rules.models import PromptEvent
from app.rules.results import Evidence
from app.rules.taxonomy import RuleCategory, RuleStatus


def _find_hits(events: list[PromptEvent], cfg: RuleConfig, include_unknown_origin: bool) -> list[dict]:
    window_ms = cfg.ng_window_seconds * 1000
    ordered = [e for _, e in sorted(enumerate(events), key=lambda p: (p[1].timestamp_ms, p[0]))]
    by_key: dict[str, list[PromptEvent]] = {}
    for e in ordered:
        by_key.setdefault(e.prompt_key, []).append(e)

    hits: list[dict] = []
    for key, evs in by_key.items():
        runs: list[list[tuple[int, bool]]] = [[]]  # (timestamp, re-shown after a dismissal)
        dismissed = False
        for e in evs:
            if e.event == "dismissed":
                dismissed = True
            elif e.event == "accepted":  # acceptance ends the sequence
                dismissed = False
                if runs[-1]:
                    runs.append([])
            else:
                if e.user_initiated is True or (e.user_initiated is None and not include_unknown_origin):
                    continue
                runs[-1].append((e.timestamp_ms, dismissed))
                dismissed = False
        for run in runs:
            for i in range(len(run)):
                j = i
                while j + 1 < len(run) and run[j + 1][0] - run[i][0] <= window_ms:
                    j += 1
                shown = j - i + 1
                reshown = sum(1 for k in range(i + 1, j + 1) if run[k][1])
                if shown >= cfg.ng_min_shown and reshown >= cfg.ng_min_reshown_after_dismissal:
                    hits.append(
                        {
                            "prompt_key": key,
                            "shown_count": shown,
                            "reshown_after_dismissal_count": reshown,
                            "window_start_ms": run[i][0],
                            "window_end_ms": run[j][0],
                        }
                    )
                    break
    return hits


class RepeatedPromptAfterDismissal(Rule):
    """NG-001: the same unprompted prompt keeps reappearing after the user dismissed it."""

    rule_id = "NG-001"
    category = RuleCategory.NAGGING
    title = "Prompt repeatedly re-shown after dismissal"

    def evaluate(self, signals, config: RuleConfig):
        th = {
            "window_seconds": config.ng_window_seconds,
            "min_shown": config.ng_min_shown,
            "min_reshown_after_dismissal": config.ng_min_reshown_after_dismissal,
            "unknown_origin_counted": False,
        }
        events = signals.prompt_events
        if not events:
            return self._insufficient("No prompt events were supplied.", th, ["prompt_events"])
        if not any(e.event == "shown" for e in events):
            return self._insufficient("No prompt 'shown' events were supplied.", th, ["prompt_events[event=shown]"])

        hits = _find_hits(events, config, include_unknown_origin=False)
        if hits:
            evidence = [
                Evidence(
                    element_id=h["prompt_key"],
                    description=(
                        f"Prompt {h['prompt_key']!r} appeared {h['shown_count']} times within "
                        f"{config.ng_window_seconds}s without user action, "
                        f"{h['reshown_after_dismissal_count']} of them after being dismissed."
                    ),
                    signals={**h, "window_seconds": config.ng_window_seconds},
                )
                for h in hits
            ]
            return self._result(
                RuleStatus.TRIGGERED,
                f"{len(hits)} prompt(s) were re-shown repeatedly after dismissal within the configured window.",
                th,
                evidence,
            )

        loose = _find_hits(events, config, include_unknown_origin=True)
        if loose:
            keys = {h["prompt_key"] for h in loose}
            missing = [
                f"prompt_events[{i}].user_initiated"
                for i, e in enumerate(events)
                if e.event == "shown" and e.user_initiated is None and e.prompt_key in keys
            ]
            return self._insufficient(
                "Repetition was seen, but it is unknown whether the prompts were caused by the user's own actions.",
                th,
                missing,
            )
        return self._result(
            RuleStatus.NOT_TRIGGERED,
            "No prompt was re-shown repeatedly after dismissal within the configured window.",
            th,
        )
