import html
import math
import re
import unicodedata

MAX_LINE_CHARS = 42
DIALOGUE_MAX_LINE_CHARS = 48
MAX_CUE_CHARS = 84
MIN_CUE_DURATION_MS = 800
MAX_CUE_DURATION_MS = 7000
MIN_CUE_GAP_MS = 40
DUPLICATE_MERGE_GAP_MS = 150
MAX_LOOP_GAP_MS = 250
SIMULTANEOUS_OVERLAP_MS = 600
TARGET_CPS = 21.0
WORD_PAUSE_SPLIT_SECONDS = 0.6
MAX_WORD_SEGMENT_SECONDS = 6.5

_ASS_TAG_RE = re.compile(r"\{[^}]*\}")
_NON_ITALIC_ASS_RE = re.compile(r"\{(?!\\i[01]\})[^}]*\}")
_AMP_CHAIN_RE = re.compile(r"&(?:(?:amp|AMP);?|(?:#0*38(?![0-9])|#[xX]0*26(?![0-9a-fA-F]));?)+")
_HTML_ITALIC_OPEN_RE = re.compile(r"(?i)<i\b[^>]*>")
_HTML_ITALIC_CLOSE_RE = re.compile(r"(?i)</i\s*>")
_HTML_OTHER_TAG_RE = re.compile(r"(?i)</?(?:font|b|u|s|span|div|br)\b[^>]*>")
_HTML_ANY_TAG_RE = re.compile(r"<[^>]+>")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MULTI_SPACE_RE = re.compile(r"[ \t\u00a0]+")
_DIALOGUE_LINE_RE = re.compile(r"^(?:[-–—])\s*\S")
_WHOLE_ITALIC_RE = re.compile(r"^\{\\i1\}(.*)\{\\i0\}$", re.S)

_URL_ONLY_RE = re.compile(r"^(?:https?://|www\.)\S+$", re.I)
_CREDIT_LINE_RE = re.compile(
    r"^(?:[\W_]*(?:synced|sync|corrected|resync(?:ed)?|encoded|ripped|subtitles?|captions?|transcript|"
    r"transcribed|translated|legendas?|legendado|traduzido|tradu[çc][ãa]o|revis[ãa]o)"
    r"(?:\s*(?:&|and|e|\+|/)\s*(?:corrected|synced|timed|edited|reviewed|revisado|revis[ãa]o|sincronizad[oa]))?"
    r"\s*(?:by|por|:)\s+.+)$",
    re.I,
)
_SUBTITLE_SITE_RE = re.compile(
    r"(?:addic7ed\.com|opensubtitles\.(?:org|com)|subscene\.com|italiansubs\.net|"
    r"uksubtitles\.ru|yifysubtitles\.[a-z]+|podnapisi\.net|tvsubtitles\.net|"
    r"legendas\.tv|pipocas\.tv|amara\.org|subdivx\.com|tusubtitulo\.com)",
    re.I,
)
_BRACKETED_NOISE_RE = re.compile(
    r"^[\[\(]\s*(?:music|m[úu]sica|applause|aplausos|silence|sil[êe]ncio)\s*[\]\)]$",
    re.I,
)
_DANGLING_END_WORDS = frozenset({
    "a", "an", "the", "to", "of", "in", "on", "at", "for", "by", "with", "from",
    "my", "your", "his", "her", "our", "their", "its", "this", "that", "these", "those",
    "o", "os", "as", "um", "uma", "uns", "umas", "de", "do", "da", "dos", "das",
    "em", "no", "na", "nos", "nas", "ao", "à", "aos", "às", "por", "pelo", "pela",
    "pelos", "pelas", "sem", "sob", "meu", "minha", "teu", "tua", "seu", "sua",
    "nosso", "nossa",
})
_BREAK_BEFORE_WORDS = frozenset({
    "and", "but", "or", "so", "because", "when", "while", "if", "that", "which",
    "where", "until", "unless", "though", "although", "before", "after", "since",
    "e", "mas", "ou", "porque", "quando", "se", "que", "onde", "para", "com",
    "como", "então", "porém", "contudo", "enquanto", "antes", "depois",
})


def strip_tags(text):
    value = _ASS_TAG_RE.sub("", text)
    value = _HTML_ANY_TAG_RE.sub("", value)
    return value


def visible_len(text):
    return len(strip_tags(text))


def normalize_for_compare(text):
    plain = strip_tags(text.replace("\\N", " ").replace("\n", " "))
    plain = unicodedata.normalize("NFKC", plain).lower()
    return _MULTI_SPACE_RE.sub(" ", plain).strip()


def _balance_italics(text):
    opens = text.count("{\\i1}")
    closes = text.count("{\\i0}")
    if opens == 0 and closes == 0:
        return text
    if opens != closes:
        return text.replace("{\\i1}", "").replace("{\\i0}", "")
    depth = 0
    for match in re.finditer(r"\{\\i([01])\}", text):
        if match.group(1) == "1":
            depth += 1
        else:
            depth -= 1
            if depth < 0:
                return text.replace("{\\i1}", "").replace("{\\i0}", "")
    if depth != 0:
        return text.replace("{\\i1}", "").replace("{\\i0}", "")
    return text


def _unescape_stack(value):
    if "&" not in value:
        return value
    out = []
    amps = []
    for ch in value:
        if ch == "&":
            amps.append(len(out))
            out.append(ch)
        elif ch == ";":
            out.append(ch)
            while amps:
                start = amps[-1]
                if len(out) - start > 40:
                    amps.clear()
                    break
                candidate = "".join(out[start:])
                decoded = html.unescape(candidate)
                if decoded == candidate:
                    amps.clear()
                    break
                amps.pop()
                del out[start:]
                for dch in decoded:
                    if dch == "&":
                        amps.append(len(out))
                    out.append(dch)
                if not decoded or decoded[-1] != ";":
                    break
        else:
            if ch.isspace() or ch in "<>":
                amps.clear()
            out.append(ch)
    return "".join(out)


def _unescape_stable(value):
    for _ in range(4):
        stacked = _unescape_stack(value)
        decoded = html.unescape(_AMP_CHAIN_RE.sub("&", stacked))
        if decoded == value:
            return decoded
        value = decoded
    return value


def clean_cue_text(text):
    if not text:
        return ""
    value = _unescape_stable(str(text))
    value = _HTML_ITALIC_OPEN_RE.sub(lambda _: "{\\i1}", value)
    value = _HTML_ITALIC_CLOSE_RE.sub(lambda _: "{\\i0}", value)
    value = _HTML_OTHER_TAG_RE.sub("", value)
    value = _NON_ITALIC_ASS_RE.sub("", value)
    value = _balance_italics(value)
    while "{\\i1}{\\i0}" in value:
        value = value.replace("{\\i1}{\\i0}", "")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = value.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    value = _CONTROL_RE.sub("", value)
    lines = []
    for raw_line in value.split("\n"):
        cleaned = _MULTI_SPACE_RE.sub(" ", raw_line).strip().replace("-->", "->")
        if cleaned and strip_tags(cleaned).strip():
            lines.append(cleaned)
    return "\n".join(lines)


def is_spam_cue(text, from_transcription=False):
    plain = strip_tags(text.replace("\\N", "\n")).strip()
    if not plain:
        return True
    lines = [line.strip() for line in plain.split("\n") if line.strip()]
    if not lines:
        return True
    if _SUBTITLE_SITE_RE.search(plain):
        return True
    if all(_URL_ONLY_RE.match(line) or _CREDIT_LINE_RE.match(line) for line in lines):
        return True
    if not from_transcription:
        return False
    joined = " ".join(lines)
    if _BRACKETED_NOISE_RE.match(joined):
        return True
    stripped = re.sub(r"^[\s\[\]\(\)\{\}♪♫#*:\-\"'\.,!?;:–—]+|[\s\[\]\(\)\{\}♪♫#*:\-\"'\.,!?;:–—]+$", "", joined)
    return not stripped


def collapse_internal_stutter(text):
    if not text:
        return ""
    lines = text.split("\n")
    output = []
    for line in lines:
        tokens = line.split(" ")
        changed = True
        while changed and len(tokens) >= 5:
            changed = False
            for size in (1, 2, 3):
                if len(tokens) < size * 5:
                    continue
                result = []
                idx = 0
                while idx < len(tokens):
                    unit = tokens[idx:idx + size]
                    if len(unit) < size:
                        result.extend(unit)
                        break
                    norm_unit = [re.sub(r"[^\w]", "", w.lower()) for w in unit]
                    if not any(norm_unit):
                        result.extend(unit)
                        idx += size
                        continue
                    reps = 1
                    for pos in range(idx + size, len(tokens) - size + 1, size):
                        nxt = tokens[pos:pos + size]
                        if [re.sub(r"[^\w]", "", w.lower()) for w in nxt] == norm_unit:
                            reps += 1
                        else:
                            break
                    if reps >= 5:
                        result.extend(tokens[idx:idx + size * 3])
                        idx += size * reps
                        changed = True
                    else:
                        result.append(tokens[idx])
                        idx += 1
                tokens = result
        output.append(" ".join(tokens))
    return "\n".join(output)


def _split_score(words, split_idx, max_line_chars):
    left_words = words[:split_idx]
    right_words = words[split_idx:]
    left_len = sum(visible_len(w) for w in left_words) + len(left_words) - 1
    right_len = sum(visible_len(w) for w in right_words) + len(right_words) - 1
    overflow = max(0, left_len - max_line_chars) + max(0, right_len - max_line_chars)
    score = overflow * 1000 + abs(left_len - right_len)
    if left_len > right_len + 6:
        score += 2
    prev_plain = strip_tags(left_words[-1])
    next_plain = strip_tags(right_words[0])
    if prev_plain and prev_plain[-1] in ".?!…":
        score -= 18
    elif prev_plain and prev_plain[-1] in ",;:—–":
        score -= 12
    prev_word = re.sub(r"^[^\w]+|[^\w]+$", "", prev_plain.lower())
    next_word = re.sub(r"^[^\w]+|[^\w]+$", "", next_plain.lower())
    if next_word in _BREAK_BEFORE_WORDS:
        score -= 6
    if prev_word in _DANGLING_END_WORDS:
        score += 14
    if split_idx == 1 and left_len <= 4:
        score += 12
    if split_idx == len(words) - 1 and right_len <= 4:
        score += 12
    return score


def _split_words_for_wrap(text):
    raw = text.split(" ")
    if len(raw) >= 2 and raw[0] in ("-", "–", "—"):
        return [raw[0] + " " + raw[1]] + raw[2:]
    return raw


def _wrap_single_block(text, max_line_chars=MAX_LINE_CHARS):
    if visible_len(text) <= max_line_chars:
        return text
    words = _split_words_for_wrap(text)
    if len(words) < 2:
        return text
    total_len = visible_len(text)
    if total_len <= max_line_chars * 2:
        best_idx = min(range(1, len(words)), key=lambda k: _split_score(words, k, max_line_chars))
        left = " ".join(words[:best_idx])
        right = " ".join(words[best_idx:])
        if visible_len(left) <= max_line_chars and visible_len(right) <= max_line_chars:
            return left + "\n" + right
    lines = []
    current = [words[0]]
    current_len = visible_len(words[0])
    for word in words[1:]:
        wlen = visible_len(word)
        if current_len + 1 + wlen <= max_line_chars:
            current.append(word)
            current_len += 1 + wlen
        else:
            lines.append(" ".join(current))
            current = [word]
            current_len = wlen
    if current:
        lines.append(" ".join(current))
    if len(lines) == 2:
        best_idx = min(range(1, len(words)), key=lambda k: _split_score(words, k, max_line_chars))
        cand_left = " ".join(words[:best_idx])
        cand_right = " ".join(words[best_idx:])
        if visible_len(cand_left) <= max_line_chars and visible_len(cand_right) <= max_line_chars:
            return cand_left + "\n" + cand_right
    return "\n".join(lines)


def wrap_subtitle_text(text, max_line_chars=MAX_LINE_CHARS):
    if not text:
        return ""
    text = text.replace("\\N", "\n")
    whole_italic = False
    match = _WHOLE_ITALIC_RE.match(text)
    if match and "{\\i" not in match.group(1):
        whole_italic = True
        inner = match.group(1)
    else:
        inner = text
    lines = [line.strip() for line in inner.split("\n") if line.strip()]
    if not lines:
        return ""
    dialogue_lines = sum(1 for line in lines if _DIALOGUE_LINE_RE.match(line))
    if len(lines) >= 2 and dialogue_lines >= 2:
        turn_limit = max(max_line_chars, DIALOGUE_MAX_LINE_CHARS)
        wrapped = [_wrap_single_block(line, turn_limit) for line in lines]
        result = "\n".join(wrapped)
    elif len(lines) <= 2 and all(visible_len(line) <= max_line_chars for line in lines):
        result = "\n".join(lines)
    else:
        joined = _MULTI_SPACE_RE.sub(" ", " ".join(lines)).strip()
        result = _wrap_single_block(joined, max_line_chars)
    if whole_italic:
        return "{\\i1}" + result + "{\\i0}"
    return result


def _max_read_duration_ms(vlen):
    return max(2500, min(MAX_CUE_DURATION_MS, vlen * 160 + 2000))


def _split_long_cue(start, end, text):
    dur = end - start
    vlen = visible_len(text)
    if vlen <= MAX_CUE_CHARS or (vlen <= 105 and dur <= MAX_CUE_DURATION_MS) or dur < MIN_CUE_DURATION_MS * 2:
        return [(start, end, text)]
    whole_italic = False
    match = _WHOLE_ITALIC_RE.match(text)
    if match and "{\\i" not in match.group(1):
        whole_italic = True
        inner = match.group(1)
    else:
        inner = text
    lines = [line.strip() for line in inner.replace("\\N", "\n").split("\n") if line.strip()]
    if len(lines) >= 2 and sum(1 for line in lines if _DIALOGUE_LINE_RE.match(line)) >= 2:
        return [(start, end, text)]
    joined = _MULTI_SPACE_RE.sub(" ", " ".join(lines)).strip()
    words = joined.split(" ")
    if len(words) < 4:
        return [(start, end, text)]
    total_vlen = max(1, visible_len(joined))
    target_half = max(MAX_LINE_CHARS, total_vlen // 2)
    best_idx = min(range(1, len(words)), key=lambda k: _split_score(words, k, target_half))
    left_text = " ".join(words[:best_idx])
    right_text = " ".join(words[best_idx:])
    left_vlen = max(1, visible_len(left_text))
    right_vlen = max(1, visible_len(right_text))
    ratio = left_vlen / (left_vlen + right_vlen)
    mid = start + max(MIN_CUE_DURATION_MS, min(dur - MIN_CUE_DURATION_MS, round(dur * ratio)))
    min_gap = MIN_CUE_GAP_MS
    if normalize_for_compare(left_text) and normalize_for_compare(left_text) == normalize_for_compare(right_text):
        min_gap = max(MIN_CUE_GAP_MS, DUPLICATE_MERGE_GAP_MS + 10, MAX_LOOP_GAP_MS + 10)
    gap = min_gap if (mid - start > min_gap + 200) else 0
    left_end = mid - gap
    if left_end <= start or end <= mid:
        return [(start, end, text)]
    if whole_italic:
        left_text = "{\\i1}" + left_text + "{\\i0}"
        right_text = "{\\i1}" + right_text + "{\\i0}"
    elif "{\\i" in inner:
        if left_text.count("{\\i1}") > left_text.count("{\\i0}"):
            left_text = left_text + "{\\i0}"
            right_text = "{\\i1}" + right_text
        left_text = _balance_italics(left_text)
        right_text = _balance_italics(right_text)
    return _split_long_cue(start, left_end, left_text) + _split_long_cue(mid, end, right_text)


def segment_words_to_cues(segments, duration_seconds=0):
    duration_ms = round(duration_seconds * 1000) if duration_seconds and duration_seconds > 0 else 0
    raw = []
    for segment in segments:
        no_speech = getattr(segment, "no_speech_prob", 0.0)
        avg_logprob = getattr(segment, "avg_logprob", 0.0)
        if no_speech >= 0.6 or avg_logprob <= -1.0:
            continue
        seg_words = getattr(segment, "words", None) or []
        usable = [
            w for w in seg_words
            if getattr(w, "word", "").strip()
            and math.isfinite(getattr(w, "start", math.nan))
            and math.isfinite(getattr(w, "end", math.nan))
            and w.end >= w.start
        ]
        if not usable:
            text = (getattr(segment, "text", "") or "").strip()
            if not text:
                continue
            start_ms = max(0, round(segment.start * 1000))
            end_ms = round(segment.end * 1000)
            if duration_ms > 0:
                end_ms = min(end_ms, duration_ms)
            if end_ms > start_ms:
                raw.append((start_ms, end_ms, text))
            continue
        buf = []
        buf_text = ""
        for word in usable:
            raw_token = word.word
            if not buf:
                buf = [word]
                buf_text = raw_token.lstrip()
                continue
            gap = word.start - buf[-1].end
            candidate_text = buf_text + raw_token
            candidate_dur = word.end - buf[0].start
            trimmed_buf = buf_text.rstrip()
            prev_ended_sentence = bool(trimmed_buf) and trimmed_buf[-1] in ".?!。？！…"
            should_break = (
                gap >= WORD_PAUSE_SPLIT_SECONDS
                or len(candidate_text.strip()) > MAX_CUE_CHARS
                or candidate_dur > MAX_WORD_SEGMENT_SECONDS
                or (prev_ended_sentence and (len(trimmed_buf) >= 20 or (buf[-1].end - buf[0].start) >= 1.5))
            )
            if should_break:
                s_ms = max(0, round(buf[0].start * 1000))
                e_ms = round(buf[-1].end * 1000)
                if duration_ms > 0:
                    e_ms = min(e_ms, duration_ms)
                flushed = _MULTI_SPACE_RE.sub(" ", buf_text).strip()
                if e_ms > s_ms and flushed:
                    raw.append((s_ms, e_ms, flushed))
                buf = [word]
                buf_text = raw_token.lstrip()
            else:
                buf.append(word)
                buf_text = candidate_text
        if buf and buf_text.strip():
            s_ms = max(0, round(buf[0].start * 1000))
            e_ms = round(buf[-1].end * 1000)
            if duration_ms > 0:
                e_ms = min(e_ms, duration_ms)
            flushed = _MULTI_SPACE_RE.sub(" ", buf_text).strip()
            if e_ms > s_ms and flushed:
                raw.append((s_ms, e_ms, flushed))
    return raw


def _collapse_repetitions(items, from_transcription):
    if not items:
        return []
    merged = []
    idx = 0
    while idx < len(items):
        start, end, text = items[idx]
        norm = normalize_for_compare(text)
        run_end = idx + 1
        while (
            run_end < len(items)
            and norm
            and normalize_for_compare(items[run_end][2]) == norm
            and items[run_end][0] - items[run_end - 1][1] <= MAX_LOOP_GAP_MS
        ):
            run_end += 1
        run = items[idx:run_end]
        if len(run) == 1 or not norm:
            merged.append((start, end, text))
            idx = run_end
            continue
        if from_transcription and len(run) >= 4:
            merged.append(run[0])
            idx = run_end
            continue
        current_start, current_end, current_text = run[0]
        for next_start, next_end, next_text in run[1:]:
            if next_start - current_end <= DUPLICATE_MERGE_GAP_MS:
                current_end = min(max(current_end, next_end), current_start + MAX_CUE_DURATION_MS)
            else:
                merged.append((current_start, current_end, current_text))
                current_start, current_end, current_text = next_start, next_end, next_text
        merged.append((current_start, current_end, current_text))
        idx = run_end
    return merged


def _combine_simultaneous_text(first_text, second_text):
    first_lines = [l.strip() for l in first_text.split("\n") if l.strip()]
    second_lines = [l.strip() for l in second_text.split("\n") if l.strip()]
    def with_dash(line):
        return line if _DIALOGUE_LINE_RE.match(line) else "- " + line
    return with_dash(first_lines[0]) + "\n" + with_dash(second_lines[0])


def _resolve_overlaps(items, duration_ms):
    resolved = []
    idx = 0
    while idx < len(items):
        cluster_start = items[idx][0]
        cluster_end = items[idx][1]
        end_idx = idx + 1
        while end_idx < len(items) and items[end_idx][0] < cluster_end and items[end_idx][0] - cluster_start < SIMULTANEOUS_OVERLAP_MS:
            cluster_end = max(cluster_end, items[end_idx][1])
            end_idx += 1
        cluster = items[idx:end_idx]
        idx = end_idx

        deduped = []
        for s, e, t in cluster:
            norm = normalize_for_compare(t)
            if deduped and norm and norm == normalize_for_compare(deduped[-1][2]):
                cap = deduped[-1][0] + MAX_CUE_DURATION_MS
                if duration_ms > 0:
                    cap = min(cap, duration_ms)
                deduped[-1] = (deduped[-1][0], min(max(deduped[-1][1], e), cap), deduped[-1][2])
            else:
                deduped.append((s, e, t))

        if len(deduped) == 2 and "\n" not in deduped[0][2] and "\n" not in deduped[1][2]:
            cap = deduped[0][0] + MAX_CUE_DURATION_MS
            if duration_ms > 0:
                cap = min(cap, duration_ms)
            merged_end = min(max(deduped[0][1], deduped[1][1]), cap)
            emitted = [[deduped[0][0], merged_end, _combine_simultaneous_text(deduped[0][2], deduped[1][2])]]
        elif len(deduped) == 1:
            emitted = [[deduped[0][0], deduped[0][1], deduped[0][2]]]
        else:
            span_start = deduped[0][0]
            span_end = max(e for _, e, _ in deduped)
            if duration_ms > 0:
                span_end = min(span_end, duration_ms)
            if end_idx < len(items) and items[end_idx][0] < span_end:
                limit = items[end_idx][0] - MIN_CUE_GAP_MS
                span_end = limit if limit >= span_start + len(deduped) else items[end_idx][0]
            n = len(deduped)
            total = span_end - span_start
            emitted = []
            if total >= n:
                slot = total / n
                for k, (_, _, t) in enumerate(deduped):
                    s = span_start + round(k * slot)
                    e = span_end if k == n - 1 else span_start + round((k + 1) * slot)
                    if k < n - 1 and e - s > MIN_CUE_GAP_MS + 200:
                        e -= MIN_CUE_GAP_MS
                    if e > s:
                        emitted.append([s, min(e, s + MAX_CUE_DURATION_MS), t])
            elif total > 0:
                for k in range(total - 1):
                    emitted.append([span_start + k, span_start + k + 1, deduped[k][2]])
                tail_text = "\n".join(t for _, _, t in deduped[total - 1:])
                emitted.append([span_start + total - 1, span_start + total, tail_text])

        for item in emitted:
            if resolved:
                prev = resolved[-1]
                if item[0] < prev[1]:
                    if item[0] - MIN_CUE_GAP_MS > prev[0]:
                        prev[1] = item[0] - MIN_CUE_GAP_MS
                    elif item[0] > prev[0]:
                        prev[1] = item[0]
                    else:
                        item[0] = prev[1]
            if item[1] > item[0]:
                resolved.append(item)
    return resolved


def _extend_short_cues(items, duration_ms, from_transcription):
    for idx, item in enumerate(items):
        start, end, text = item
        vlen = visible_len(text)
        desired = max(MIN_CUE_DURATION_MS, min(MAX_CUE_DURATION_MS, math.ceil(vlen * 1000 / TARGET_CPS)))
        if from_transcription:
            desired = min(desired, _max_read_duration_ms(vlen))
        ceiling = duration_ms if duration_ms > 0 else start + MAX_CUE_DURATION_MS
        if idx + 1 < len(items):
            next_item = items[idx + 1]
            gap_needed = MIN_CUE_GAP_MS
            if normalize_for_compare(text) and normalize_for_compare(text) == normalize_for_compare(next_item[2]):
                gap_needed = max(MIN_CUE_GAP_MS, DUPLICATE_MERGE_GAP_MS + 10, MAX_LOOP_GAP_MS + 10)
            ceiling = min(ceiling, next_item[0] - gap_needed)
        target_end = min(start + desired, ceiling)
        if target_end > end:
            item[1] = target_end


def _stabilize_transcription_text(text):
    current = collapse_internal_stutter(text)
    for _ in range(4):
        wrapped = wrap_subtitle_text(current, MAX_LINE_CHARS)
        collapsed = collapse_internal_stutter(wrapped)
        if collapsed == wrapped:
            return collapsed
        current = collapsed
    return wrap_subtitle_text(current, MAX_LINE_CHARS)


def normalize_cue_tuples(cues, duration_seconds=0, from_transcription=False, preserve_timestamps=False):
    duration_ms = round(duration_seconds * 1000) if duration_seconds and duration_seconds > 0 else 0
    if preserve_timestamps:
        result = []
        for start, end, text in cues:
            cleaned = clean_cue_text(text)
            wrapped = wrap_subtitle_text(cleaned, MAX_LINE_CHARS) if cleaned else str(text).strip()
            result.append((int(start), int(end), wrapped))
        return result

    cleaned_items = []
    for start, end, text in cues:
        s = max(0, int(start))
        e = int(end)
        if duration_ms > 0:
            e = min(e, duration_ms)
        if e <= s:
            continue
        cleaned = clean_cue_text(text)
        if from_transcription:
            cleaned = _stabilize_transcription_text(cleaned)
        if not cleaned or is_spam_cue(cleaned, from_transcription=from_transcription):
            continue
        cleaned_items.append((s, e, cleaned))

    cleaned_items.sort(key=lambda item: (item[0], item[1]))
    deduped = _collapse_repetitions(cleaned_items, from_transcription)

    capped = []
    for start, end, text in deduped:
        cap = start + MAX_CUE_DURATION_MS
        if from_transcription:
            cap = min(cap, start + _max_read_duration_ms(visible_len(text)))
        if duration_ms > 0:
            cap = min(cap, duration_ms)
        end = min(end, cap)
        if end > start:
            capped.append((start, end, text))

    non_overlapping = _resolve_overlaps(capped, duration_ms)
    merged_after_overlap = _collapse_repetitions([(s, e, t) for s, e, t in non_overlapping], from_transcription)
    non_overlapping = [[s, e, t] for s, e, t in merged_after_overlap]
    _extend_short_cues(non_overlapping, duration_ms, from_transcription)

    if from_transcription:
        current = non_overlapping
        for _ in range(4):
            expanded = []
            did_split = False
            for start, end, text in current:
                pieces = _split_long_cue(start, end, text)
                if len(pieces) > 1:
                    did_split = True
                for piece_start, piece_end, piece_text in pieces:
                    piece_text = _stabilize_transcription_text(piece_text)
                    cap = min(piece_start + MAX_CUE_DURATION_MS, piece_start + _max_read_duration_ms(visible_len(piece_text)))
                    if duration_ms > 0:
                        cap = min(cap, duration_ms)
                    piece_end = min(piece_end, cap)
                    if piece_end > piece_start:
                        expanded.append([piece_start, piece_end, piece_text])
            if did_split:
                collapsed = _collapse_repetitions([(s, e, t) for s, e, t in expanded], from_transcription)
                expanded = [[s, e, t] for s, e, t in collapsed]
            _extend_short_cues(expanded, duration_ms, from_transcription)
            if not did_split and len(expanded) == len(current):
                current = expanded
                break
            current = expanded
        expanded = current
    else:
        expanded = non_overlapping

    return [(item[0], item[1], wrap_subtitle_text(item[2], MAX_LINE_CHARS)) for item in expanded]


def assert_invariants(cues, duration_seconds=0, preserve_timestamps=False):
    duration_ms = round(duration_seconds * 1000) if duration_seconds and duration_seconds > 0 else 0
    prev_start = -1
    prev_end = -1
    for item in cues:
        start = item.start if hasattr(item, "start") else item[0]
        end = item.end if hasattr(item, "end") else item[1]
        text = item.text if hasattr(item, "text") else item[2]
        if start < 0 or end <= start:
            raise ValueError("invariant_invalid_cue_bounds")
        if duration_ms > 0 and end > duration_ms + (2000 if preserve_timestamps else 0):
            raise ValueError("invariant_cue_exceeds_duration")
        if start < prev_start:
            raise ValueError("invariant_unordered_cues")
        if not preserve_timestamps:
            if start < prev_end:
                raise ValueError("invariant_overlapping_cues")
            if end - start > MAX_CUE_DURATION_MS:
                raise ValueError("invariant_cue_duration_exceeded")
        if not strip_tags(str(text).replace("\\N", "\n")).strip():
            raise ValueError("invariant_empty_cue_text")
        if "\t" in str(text):
            raise ValueError("invariant_tab_in_cue_text")
        prev_start = start
        prev_end = end


def _event_text_with_style_italics(ssa_file, cue):
    from pysubs2.formats.substation import parse_tags
    from pysubs2.ssastyle import SSAStyle
    styles = getattr(ssa_file, "styles", None) or {}
    style = styles.get(getattr(cue, "style", "Default"), SSAStyle.DEFAULT_STYLE)
    if not getattr(style, "italic", False) and "{\\" not in cue.text:
        return cue.text
    parts = []
    for fragment, sty in parse_tags(cue.text, style, styles):
        if not fragment:
            continue
        if sty.italic:
            parts.append("{\\i1}" + fragment + "{\\i0}")
        else:
            parts.append(fragment)
    return "".join(parts).replace("{\\i0}{\\i1}", "")


def polish_ssa(ssa_file, duration_seconds=0, from_transcription=False, preserve_timestamps=False):
    import pysubs2
    tuples = [
        (cue.start, cue.end, _event_text_with_style_italics(ssa_file, cue))
        for cue in ssa_file
        if not getattr(cue, "is_comment", False) and not getattr(cue, "is_drawing", False)
    ]
    normalized = normalize_cue_tuples(
        tuples,
        duration_seconds=duration_seconds,
        from_transcription=from_transcription,
        preserve_timestamps=preserve_timestamps,
    )
    output = pysubs2.SSAFile()
    for start, end, text in normalized:
        output.append(pysubs2.SSAEvent(start=start, end=end, text=text.replace("\n", "\\N")))
    assert_invariants(output, duration_seconds=duration_seconds, preserve_timestamps=preserve_timestamps)
    return output
