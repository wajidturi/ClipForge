"""Runs: "make N Shorts from these sources".

`create_run` stores the request and queues `run.select`, which:
  1. loads every source's scored sentences
  2. builds candidate windows (skipping ranges already used by earlier Shorts)
  3. picks: no-AI heuristic, or AI (smart = candidate summaries, deep = full text)
     - AI unreachable/invalid -> falls back to the heuristic and says so
     - AI picks fewer than asked -> topped up with the best remaining candidates
  4. validates (whole sentences, enough speech, length cap of the chosen preset,
     no overlaps, a fair share per source)
  5. saves candidates and Shorts (status `picked`) for review/rendering
"""

from __future__ import annotations

import functools
import math
import uuid
from dataclasses import asdict
from typing import Any, Literal

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from cutify.ai.base import AIError, Usage
from cutify.ai.registry import make_provider
from cutify.core.logging import get_logger
from cutify.db.base import utcnow
from cutify.db.enums import (
    RunStatus,
    RunTrigger,
    ShortFormat,
    ShortStatus,
    SignalType,
    SourceStatus,
)
from cutify.db.models import (
    Candidate as CandidateRow,
)
from cutify.db.models import (
    Job,
    Run,
    RunSource,
    Segment,
    Short,
    ShortPart,
    Signal,
    Source,
    Transcript,
)
from cutify.db.session import get_sessionmaker
from cutify.jobs import queue
from cutify.jobs.registry import JobContext, PermanentJobError
from cutify.pipeline.ingest.timewin import InvalidTimeError, make_window
from cutify.pipeline.selection import Candidate, Pick, Sent, podcast
from cutify.pipeline.selection import scenes as scene_sel
from cutify.pipeline.selection.ai_picker import ai_picks
from cutify.pipeline.selection.callbacks import find_callbacks
from cutify.pipeline.selection.heuristic import heuristic_picks
from cutify.pipeline.selection.validate import validate
from cutify.pipeline.selection.windows import LENGTHS, LengthPreset, build_candidates
from cutify.services import analyze, settings_store, versions
from cutify.services import sources as sources_svc

log = get_logger(__name__)

PickMode = Literal["free", "smart", "deep", "whole", "custom"]
# Modes that pick on their own (not from speech windows): deep = whole action scenes,
# custom = exactly the range the user typed.
OWN_PICKERS = ("deep", "custom")
CUSTOM_MAX_S = 20 * 60
SELECT_JOB = "run.select"
POD_AI_MAX = 14  # podcast candidates the AI reads in full
INACTIVE = (ShortStatus.rejected, ShortStatus.dropped)


class RunInputError(ValueError):
    pass


def create_run(
    db: Session,
    source_ids: list[uuid.UUID],
    *,
    n: int,
    pick_mode: PickMode,
    topic: str | None = None,
    ai_model: str | None = None,
    render: dict[str, Any] | None = None,
    length: LengthPreset = "short",
    start: str | None = None,
    end: str | None = None,
    trigger: RunTrigger = RunTrigger.manual,
    content_type: str | None = None,
) -> tuple[Run, Job]:
    if not source_ids:
        raise RunInputError("choose at least one source")
    try:
        win = make_window(start, end)
    except InvalidTimeError as e:
        raise RunInputError(str(e)) from None
    if pick_mode == "custom":
        if win is None or win.end_s is None or not start:
            raise RunInputError("enter a start and an end time, e.g. 02:33:58 to 02:35:15")
        if win.end_s - win.start_s > CUSTOM_MAX_S:
            raise RunInputError("a custom clip can be at most 20 minutes long")
    srcs = db.scalars(select(Source).where(Source.id.in_(source_ids))).all()
    if len(srcs) != len(set(source_ids)):
        raise RunInputError("some sources do not exist")
    archived = [s.title or s.url for s in srcs if s.status == SourceStatus.archived]
    if archived:
        raise RunInputError(
            "the video was removed to free space; download it again first: "
            + ", ".join(archived[:3])
        )
    not_ready = [s.title or s.url for s in srcs if s.status != SourceStatus.ready]
    if not_ready:
        raise RunInputError(f"not analysed yet: {', '.join(not_ready[:3])}")
    if pick_mode == "custom" and win is not None:
        late = [s.title or s.url for s in srcs if s.duration_s and win.start_s >= s.duration_s]
        if late:
            raise RunInputError(f"the start time is after the end of: {', '.join(late[:3])}")
    elif win is not None:
        outside = [s.title or s.url for s in srcs if not _range_overlaps(s, win.start_s, win.end_s)]
        if outside:
            raise RunInputError(
                f"the time range is outside the analysed part of: {', '.join(outside[:3])}"
            )
    for src in srcs:  # chosen on Create: remembered on the source
        sources_svc.set_content_type(src, content_type)
    settings = settings_store.effective(db)
    uses_ai = pick_mode not in ("free", "whole") and settings.ai_provider != "none"
    run = Run(
        trigger=trigger,
        params={
            "source_ids": [str(s) for s in source_ids],
            "n": n,
            "pick_mode": pick_mode,
            "topic": topic,
            "render": render,
            "length": length,
            "range": [win.start_s, win.end_s] if win else None,
        },
        status=RunStatus.queued,
        ai_provider=settings.ai_provider if uses_ai else None,
        ai_model=(ai_model or settings.ollama_model) if uses_ai else None,
    )
    db.add(run)
    db.flush()
    db.add_all(RunSource(run_id=run.id, source_id=s.id) for s in srcs)
    job = queue.enqueue(
        db,
        SELECT_JOB,
        {"run_id": str(run.id)},
        label=(
            "Use the whole clips"
            if pick_mode == "whole"
            else "Cut the chosen time range"
            if pick_mode == "custom"
            else f"Find {n} action scene{'s' if n > 1 else ''}"
            if pick_mode == "deep"
            else f"Pick {n} moment{'s' if n > 1 else ''} ({pick_mode})"
        ),
        # AI runs share the GPU with transcription: keep them on the ml worker.
        caps=("cpu", "ml") if uses_ai else ("cpu",),
        run_id=run.id,
        subject=("run", run.id),
        max_attempts=2,
    )
    db.commit()
    return run, job


def _range_overlaps(src: Source, a: float, b: float | None) -> bool:
    """Does [a, b) touch the analysed part of the source?"""
    lo = src.window_start_s or 0.0
    hi = src.window_end_s or src.duration_s
    return (hi is None or a < hi) and (b is None or b > lo)


def in_range(lst: list[Sent], rng: list[float | None] | None) -> list[Sent]:
    """Only the sentences inside the run's time range (all when there is none)."""
    if not rng:
        return lst
    a, b = float(rng[0] or 0.0), rng[1]
    return [x for x in lst if x.start >= a and (b is None or x.end <= float(b))]


def _tag_types(tags: list[Any]) -> tuple[str, ...]:
    return tuple(
        sorted({str(t.get("type")) for t in tags if isinstance(t, dict) and t.get("type")})
    )


def load_sentences(s: Session, source_id: uuid.UUID) -> list[Sent]:
    rows = s.execute(
        select(Segment)
        .join(Transcript, Transcript.id == Segment.transcript_id)
        .where(Transcript.source_id == source_id)
        .order_by(Segment.idx)
    ).scalars()
    return [
        Sent(str(source_id), r.idx, r.start_s, r.end_s, r.text, r.heat, _tag_types(r.tags or []))
        for r in rows
    ]


def used_ranges(s: Session, source_ids: list[uuid.UUID]) -> dict[str, list[tuple[float, float]]]:
    rows = s.execute(
        select(Short.source_id, ShortPart.start_s, ShortPart.end_s)
        .join(ShortPart, ShortPart.short_id == Short.id)
        .where(Short.source_id.in_(source_ids), Short.status.not_in(INACTIVE))
    ).all()
    out: dict[str, list[tuple[float, float]]] = {}
    for sid, a, b in rows:
        out.setdefault(str(sid), []).append((a, b))
    return out


def _set_run(run_id: uuid.UUID, **values: Any) -> None:
    with get_sessionmaker()() as s:
        run = s.get(Run, run_id)
        if run is not None:
            for k, v in values.items():
                setattr(run, k, v)
            s.commit()


WHOLE_MAX_S = 180.0


def whole_picks(
    pool: list[Candidate], sents: dict[str, list[Sent]], credits: dict[str, str | None]
) -> list[Pick]:
    """'Use the whole clip': one Short per source spanning all of its speech (an
    uploaded short clip), texts taken from its best moment. Sources longer than
    3 minutes get their best moment instead."""
    out: list[Pick] = []
    for sid, lst in sents.items():
        if not lst:
            continue
        if lst[-1].end - lst[0].start <= WHOLE_MAX_S:
            # One candidate spanning all the speech: works for clips shorter than the
            # usual moment windows too; the texts come from the whole clip.
            hot = max(lst, key=lambda x: x.heat)
            whole = Candidate(
                id=1,
                source_id=sid,
                start=lst[0].start,
                end=lst[-1].end,
                score=max(x.heat for x in lst),
                first=0,
                last=len(lst) - 1,
                peak=hot.start,
                tags=sorted({t for x in lst for t in x.tags}),
                head=lst[0].text,
                tail=lst[-1].text,
                text=" ".join(x.text for x in lst),
            )
            best = heuristic_picks([whole], n=1, credit_for=credits)
            if best:
                p = best[0]
                p.start, p.end, p.reason = whole.start, whole.end, "whole clip"
                out.append(p)
            continue
        own = [c for c in pool if c.source_id == sid]
        best = heuristic_picks(own, n=1, credit_for=credits) if own else []
        out += best[:1]
    return out


def _scene_marks(
    s: Session, source_id: uuid.UUID
) -> tuple[list[float], list[tuple[float, float, str]]]:
    rows = s.execute(
        select(Signal.type, Signal.start_s, Signal.end_s, Signal.meta).where(
            Signal.source_id == source_id
        )
    ).all()
    cuts = [a for t, a, _, _ in rows if t == SignalType.cut]
    marks = [
        (a, b, str((meta or {}).get("kind") or t)) for t, a, b, meta in rows if t != SignalType.cut
    ]
    return cuts, marks


def _span(cid: int, sid: str, a: float, b: float, score: float, lst: list[Sent],
          tags: list[str]) -> Candidate:  # fmt: skip
    inside = [x for x in lst if x.end > a and x.start < b]
    hot = max(inside, key=lambda x: x.heat) if inside else None
    return Candidate(
        id=cid,
        source_id=sid,
        start=a,
        end=b,
        score=score,
        first=inside[0].idx if inside else 0,
        last=inside[-1].idx if inside else 0,
        peak=hot.start if hot else a,
        tags=sorted(set(tags) | {t for x in inside for t in x.tags}),
        head=inside[0].text if inside else "",
        tail=inside[-1].text if inside else "",
        text=" ".join(x.text for x in inside),
    )


def own_candidates(
    mode: str,
    srcs: dict[str, Source],
    sents: dict[str, list[Sent]],
    used: dict[str, list[tuple[float, float]]],
    rng: list[float | None] | None,
    settings: Any,
) -> list[Candidate]:
    """Deep: the action scenes of every source; custom: the typed range per source."""
    out: list[Candidate] = []
    for sid, src in srcs.items():
        lst = sents.get(sid, [])
        if mode == "custom":
            assert rng is not None
            a, b = float(rng[0] or 0.0), float(rng[1] or 0.0)
            if src.duration_s:
                b = min(b, src.duration_s)
            if b - a >= 1:
                score = max((x.heat for x in lst), default=50.0)
                out.append(_span(len(out) + 1, sid, a, b, score, lst, ["custom"]))
            continue
        act = scene_sel.activity_from_curves(analyze.load_curves(settings, uuid.UUID(sid)))
        if act is None:
            continue
        with get_sessionmaker()() as s:
            cuts, marks = _scene_marks(s, uuid.UUID(sid))
        window = (float(rng[0] or 0.0), rng[1]) if rng else None
        for sc in scene_sel.find_scenes(
            act, cuts=cuts, spikes=marks, window=window, exclude=used.get(sid)
        ):
            out.append(_span(len(out) + 1, sid, sc.start, sc.end, sc.score, lst, sc.kinds))
    out.sort(key=lambda c: -c.score)
    for i, c in enumerate(out, start=1):
        c.id = i
    return out


def write_up(
    provider: Any,
    pool: list[Candidate],
    *,
    n: int,
    per_source: int,
    credits: dict[str, str | None],
    titles: dict[str, str],
    topic: str | None,
    timeout: float,
) -> tuple[list[Pick], Usage, list[str]]:
    """Choose among ready-made spans (best first) and write their texts. The spans stay
    exactly as found: the AI may not trim a scene or a typed range."""
    notes: list[str] = []
    usage = Usage(provider="none", model="action scenes")
    by_id = {c.id: c for c in pool}
    picks: list[Pick] = []
    if provider is not None:
        ask = pool[: max(3 * n, 12)]
        try:
            picks, usage, notes = ai_picks(
                provider,
                ask,
                n=n,
                credits=credits,
                topic=topic,
                deep=True,
                timeout=timeout,
                length=(min(c.duration for c in ask), max(c.duration for c in ask)),
            )
        except AIError as e:
            notes.append(f"AI unavailable, used signal scores instead: {e}")
    per: dict[str, int] = {}
    out: list[Pick] = []

    def take(p: Pick, c: Candidate) -> None:
        p.start, p.end, p.candidate_id = c.start, c.end, c.id
        per[c.source_id] = per.get(c.source_id, 0) + 1
        out.append(p)

    for p in picks:
        c = by_id.get(p.candidate_id or -1)
        fits = c is not None and len(out) < n and per.get(c.source_id, 0) < per_source
        if c is not None and fits and all(q.candidate_id != c.id for q in out):
            take(p, c)
    taken = {p.candidate_id for p in out}
    for c in pool:  # best first: top up with the strongest remaining scenes
        if len(out) >= n:
            break
        if c.id in taken or per.get(c.source_id, 0) >= per_source:
            continue
        p = heuristic_picks([c], n=1, credit_for=credits)[0]
        if not c.text:  # nothing said in it: name the scene instead
            name = titles.get(c.source_id) or "Action scene"
            p.hook, p.keywords, p.hashtags = "WAIT FOR IT", [], []
            p.title = f"{p.credit}: {name}" if p.credit and p.credit not in name else name
        p.reason = "action scene: " + (", ".join(c.tags) or "motion")
        take(p, c)
    return out, usage, notes


def select_moments(ctx: JobContext, run_id: uuid.UUID) -> dict[str, Any]:
    settings = settings_store.effective()
    with get_sessionmaker()() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise PermanentJobError("run was deleted")
        params = dict(run.params)
        source_ids = [uuid.UUID(x) for x in params["source_ids"]]
        srcs = {str(x.id): x for x in s.scalars(select(Source).where(Source.id.in_(source_ids)))}
        rng = params.get("range")
        sents = {str(sid): in_range(load_sentences(s, sid), rng) for sid in source_ids}
        # podcasts: no gameplay signals, so the words decide (selection/podcast.py)
        podcast_ids = {sid for sid, src in srcs.items() if src.content_type == "podcast"}
        for sid in podcast_ids:
            sents[sid] = podcast.rescore(sents.get(sid) or [])
        used = used_ranges(s, source_ids)
        ai_model = run.ai_model
        run_uses_ai = run.ai_provider is not None
    _set_run(run_id, status=RunStatus.running, started_at=utcnow(), error=None)
    n, mode, topic = int(params["n"]), str(params["pick_mode"]), params.get("topic")
    lengths = LENGTHS.get(str(params.get("length") or "short"), LENGTHS["short"])
    # A fair share per source: several sources still give variety, one long video can
    # give all N (old rule: at most 2 per source per run).
    with_text = sum(1 for lst in sents.values() if lst) or 1
    per_source = max(2, math.ceil(n / with_text))
    credits = {sid: (src.channel_name or None) for sid, src in srcs.items()}
    warnings: list[str] = []

    ctx.progress(5, "finding candidate moments")
    k = max(settings.candidates_k, 2 * n)
    pool: list[Candidate] = []
    for sid, lst in sents.items() if mode not in OWN_PICKERS else ():
        if not lst:
            what = "in the chosen time range" if rng else ""
            warnings.append(f"{srcs[sid].title or sid}: no transcript sentences {what}".strip())
            continue
        pool += build_candidates(
            lst,
            k=k,
            exclude=used.get(sid),
            min_len=lengths.min_len,
            max_len=lengths.max_len,
            min_talk=lengths.min_talk,
            target=lengths.target,
            quiet_ok=bool(rng),  # a range the user chose: calm parts are fine too
            scorer=functools.partial(
                podcast.window_score, min_talk=lengths.min_talk, target=lengths.target
            )
            if sid in podcast_ids
            else None,
        )
    pool.sort(key=lambda c: -c.score)
    pool = pool[:k]
    for i, c in enumerate(pool, start=1):
        c.id = i
    if mode in OWN_PICKERS:
        ctx.progress(15, "finding action scenes" if mode == "deep" else "cutting the range")
        pool = own_candidates(mode, srcs, sents, used, rng, settings)
        if not pool:
            msg = (
                "No action scenes found: analyse the source with “Analyse the picture” on."
                if mode == "deep"
                else "The chosen time range is outside the video."
            )
            _set_run(run_id, status=RunStatus.failed, finished_at=utcnow(), error=msg)
            raise PermanentJobError(msg)
    if not pool and not (mode == "whole" and any(sents.values())):
        _set_run(
            run_id,
            status=RunStatus.failed,
            finished_at=utcnow(),
            error=(
                "No usable moments in the chosen time range: try a longer range."
                if rng
                else "No usable moments: the sources have too little speech or are all used "
                "already."
            ),
        )
        where = " in the chosen time range (try a longer range)" if rng else ""
        raise PermanentJobError(f"no candidate moments found{where}")
    ctx.check_cancelled()

    if mode == "whole":
        usage = Usage(provider="none", model="whole clip")
        accepted, provider = whole_picks(pool, sents, credits), None
        rejected: list[Pick] = []
    elif mode in OWN_PICKERS:
        provider = make_provider(settings, ai_model) if run_uses_ai else None
        if provider is not None:
            ctx.progress(40, f"asking {provider.model} to write the titles")
        one = mode == "custom"  # custom: one Short per source, exactly the range
        accepted, usage, notes = write_up(
            provider,
            pool,
            n=len(pool) if one else n,
            per_source=1 if one else per_source,
            credits=credits,
            titles={sid: (src.title or "") for sid, src in srcs.items()},
            topic=topic,
            timeout=settings.ai_timeout_s,
        )
        warnings += notes
        rejected = []
    else:
        usage = Usage(provider="none", model="heuristic")
        picks: list[Pick]
        provider = make_provider(settings, ai_model) if mode != "free" and run_uses_ai else None
        if provider is None:
            picks = heuristic_picks(pool, n=n, credit_for=credits, per_source=per_source)
        else:
            ctx.progress(25, f"asking {provider.model} to choose")
            try:
                pod = bool(podcast_ids)
                picks, usage, notes = ai_picks(
                    provider,
                    # podcasts: the model reads the whole text of the best few
                    pool[: max(POD_AI_MAX, 2 * n)] if pod else pool,
                    n=n,
                    credits=credits,
                    topic=topic,
                    deep=mode == "deep" or pod,
                    timeout=settings.ai_timeout_s,
                    length=(lengths.min_len, lengths.max_len),
                    podcast=pod,
                )
                warnings += notes
            except AIError as e:
                warnings.append(f"AI unavailable, used signal scores instead: {e}")
                picks = heuristic_picks(pool, n=n, credit_for=credits, per_source=per_source)
        ctx.check_cancelled()

        ctx.progress(85, "checking the picks")
        rules = functools.partial(
            validate,
            per_source=per_source,
            min_talk=lengths.min_talk,
            max_span=lengths.max_span,
            whole_thoughts=bool(podcast_ids),
        )
        accepted, rejected = rules(picks, sents, n=n, used=used)
        if len(accepted) < n:  # top up with the best remaining candidates
            taken = {p.candidate_id for p in accepted}
            extra = heuristic_picks(
                [c for c in pool if c.id not in taken],
                n=n,
                credit_for=credits,
                per_source=per_source,
            )
            more, more_rej = rules(
                extra,
                sents,
                n=n - len(accepted),
                used={
                    sid: used.get(sid, [])
                    + [(p.start, p.end) for p in accepted if p.source_id == sid]
                    for sid in sents
                },
            )
            for p in more:
                p.reason = "filled by signal score: " + p.reason
            if more and provider is not None:
                warnings.append(
                    f"AI picked {len(accepted)} usable moments; {len(more)} added by signal score"
                )
            accepted += more
            rejected += [r for r in more_rej if not any("enough Shorts" in i for i in r.issues)]

    callbacks = [
        {
            "setup_start": cb.setup.start,
            "setup_text": cb.setup.text,
            "payoff_start": cb.payoff.start,
            "payoff_text": cb.payoff.text,
            "shared": list(cb.shared),
            "gap_s": round(cb.gap_s),
            "score": cb.score,
        }
        for lst in sents.values()
        for cb in find_callbacks(lst, limit=5)
    ]
    created: list[Short] = []
    with get_sessionmaker()() as s:
        s.add_all(
            CandidateRow(
                run_id=run_id,
                source_id=uuid.UUID(c.source_id),
                start_s=c.start,
                end_s=c.end,
                score=c.score,
                tags=c.tags,
                head_text=c.head,
                tail_text=c.tail,
                rank=c.id,
            )
            for c in pool
        )
        from cutify.services import insights

        creators: dict[str, str | None] = {}
        for p in accepted:
            # rules the user turned on in Insights nudge the score (Phase 9d)
            if p.source_id not in creators:
                creators[p.source_id] = insights.creator_name(s, uuid.UUID(p.source_id))
            factor, why = insights.rank_factor(
                s, length_s=p.end - p.start, hook=p.hook, creator=creators[p.source_id]
            )
            if why:
                p.score *= factor
                p.reason = (p.reason + " · Learned: " + "; ".join(why)).strip(" ·")
        for p in accepted:
            short = Short(
                run_id=run_id,
                source_id=uuid.UUID(p.source_id),
                format=ShortFormat.moment,
                hook=p.hook[:120],
                title=p.title[:200],
                hashtags=p.hashtags,
                keywords=p.keywords,
                credit=p.credit,
                score=round(p.score, 1),
                ai_reason=p.reason[:1000],
                status=ShortStatus.picked,
            )
            s.add(short)
            s.flush()
            label = "exact" if mode == "custom" else None  # render keeps it whole
            s.add(ShortPart(short_id=short.id, idx=0, start_s=p.start, end_s=p.end, label=label))
            created.append(short)
        render_opts = params.get("render")
        if render_opts is not None or settings.auto_render:
            # one-click flow (Create -> template) or Settings -> "Render picks automatically"
            for short in created:
                versions.enqueue_render(s, short, dict(render_opts or {}))
        run = s.get(Run, run_id)
        assert run is not None
        run.status = RunStatus.succeeded
        run.finished_at = utcnow()
        run.ai_usage = asdict(usage)
        run.result = {
            "picked": len(accepted),
            "candidates": len(pool),
            "warnings": warnings,
            "rejected": [
                {"start": r.start, "end": r.end, "hook": r.hook, "issues": r.issues}
                for r in rejected
            ][:20],
            "callbacks": callbacks,
        }
        s.commit()
    log.info(
        "run.selected", run_id=str(run_id), picked=len(accepted), mode=mode, warnings=len(warnings)
    )
    return {"picked": len(accepted), "candidates": len(pool), "warnings": warnings}


FINISHED = (RunStatus.succeeded, RunStatus.failed, RunStatus.cancelled)


def clear_runs(db: Session, run_id: uuid.UUID | None = None) -> int:
    """Remove finished runs from the list (one, or all of them). The Shorts they made
    stay in the library; only the run record and its candidate list go. Queued or
    running runs are never touched."""
    stmt = select(Run).where(Run.status.in_(FINISHED))
    if run_id is not None:
        stmt = stmt.where(Run.id == run_id)
    runs = list(db.scalars(stmt))
    if not runs:
        return 0
    ids = [r.id for r in runs]
    custom = [r.id for r in runs if (r.params or {}).get("pick_mode") == "custom"]
    if custom:  # the render recognises old Custom Shorts by their run: keep that on the part
        db.execute(
            update(ShortPart)
            .where(ShortPart.short_id.in_(select(Short.id).where(Short.run_id.in_(custom))))
            .values(label="exact")
        )
    db.execute(delete(CandidateRow).where(CandidateRow.run_id.in_(ids)))
    db.execute(delete(RunSource).where(RunSource.run_id.in_(ids)))
    db.execute(update(Short).where(Short.run_id.in_(ids)).values(run_id=None))
    db.execute(update(Job).where(Job.run_id.in_(ids)).values(run_id=None))
    db.execute(delete(Run).where(Run.id.in_(ids)))
    db.commit()
    return len(ids)


def stop_run(run_id: uuid.UUID) -> None:
    """After a stop: a run still picking ends as cancelled."""
    with get_sessionmaker()() as s:
        run = s.get(Run, run_id)
        if run is not None and run.status in (RunStatus.queued, RunStatus.running):
            run.status = RunStatus.failed
            run.finished_at = utcnow()
            run.error = "Cancelled"
            s.commit()


def fail_run(run_id: uuid.UUID, error: str) -> None:
    _set_run(run_id, status=RunStatus.failed, finished_at=utcnow(), error=error[:1000])
