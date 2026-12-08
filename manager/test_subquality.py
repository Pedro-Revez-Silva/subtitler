import json
import os
import random
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pysubs2
from subquality import (
    MAX_CUE_DURATION_MS,
    MAX_LINE_CHARS,
    assert_invariants,
    clean_cue_text,
    collapse_internal_stutter,
    is_spam_cue,
    normalize_cue_tuples,
    polish_ssa,
    segment_words_to_cues,
    strip_tags,
    visible_len,
    wrap_subtitle_text,
)
import test_manager as fixtures


class SubqualityUnitTests(unittest.TestCase):
    def test_clean_cue_text_strips_noise_tags_and_decodes_entities_to_fixed_point(self):
        raw = "{\\an8}<font color=\"#fff\"><i>Hello &amp;amp;amp;amp;amp; welcome</i></font>\\N<b>Next &quot;line&quot;</b>"
        cleaned = clean_cue_text(raw)
        self.assertEqual(cleaned, "{\\i1}Hello & welcome{\\i0}\nNext \"line\"")
        self.assertEqual(clean_cue_text(cleaned), cleaned)
        self.assertEqual(clean_cue_text("\\n"), "")
        self.assertEqual(clean_cue_text("&#92;n"), "")
        self.assertEqual(clean_cue_text("&#92;<b></b>n"), "")
        self.assertEqual(clean_cue_text("&#92;<i></i>n"), "")
        self.assertEqual(clean_cue_text("&#92;<i><i></i></i>n"), "")
        self.assertEqual(clean_cue_text("Hello &#1; world"), "Hello world")
        self.assertEqual(clean_cue_text("&" + "amp" * 8 + "lt hello"), "< hello")
        self.assertEqual(clean_cue_text("&" + "amp#38" * 12 + "lt hello"), "< hello")
        self.assertEqual(clean_cue_text("&#380;"), "ż")
        self.assertEqual(clean_cue_text("&#10;"), "")
        self.assertEqual(clean_cue_text("&amp" + "&#59;amp" * 5 + "&#59;lt&#59;b&gt;Hi&lt;/b&gt;"), "Hi")
        self.assertEqual(clean_cue_text("00&#58;00&#58;10,000 --&gt; 00&#58;00&#58;12,000"), "00:00:10,000 -> 00:00:12,000")

    def test_clean_cue_text_decodes_large_nested_entities_in_linear_time(self):
        nested = "&" + ("amp;" * 64000) + "lt;"
        start = time.monotonic()
        decoded = clean_cue_text(nested + "b&gt;Hello&lt;/b&gt;")
        elapsed = time.monotonic() - start
        self.assertEqual(decoded, "Hello")
        self.assertLess(elapsed, 2.0)

    def test_overlap_cluster_preserves_later_cue_and_dedup_preserves_distinct_utterances(self):
        cues = [
            (1000, 6000, "Line A1\nLine A2"),
            (1100, 6000, "Line B1\nLine B2"),
            (1200, 6000, "Line C1\nLine C2"),
            (2000, 2350, "Wait!"),
        ]
        out = normalize_cue_tuples(cues, duration_seconds=20, from_transcription=False)
        assert_invariants(out, duration_seconds=20)
        self.assertEqual(len(out), 4)
        self.assertEqual(out[-1][2], "Wait!")
        self.assertEqual(normalize_cue_tuples(out, duration_seconds=20, from_transcription=False), out)

        spaced = [
            (1000, 5000, "Get down!"),
            (6000, 10000, "Get down!"),
            (11000, 15000, "Get down!"),
            (16000, 20000, "Get down!"),
        ]
        spaced_out = normalize_cue_tuples(spaced, duration_seconds=30, from_transcription=True)
        self.assertEqual(len(spaced_out), 4)

        short_loop_gap = [
            (1000, 1300, "Here."),
            (1800, 2100, "Here."),
            (2600, 2900, "Here."),
            (3400, 3700, "Here."),
        ]
        short_first = normalize_cue_tuples(short_loop_gap, duration_seconds=10, from_transcription=True)
        short_second = normalize_cue_tuples(short_first, duration_seconds=10, from_transcription=True)
        self.assertEqual(len(short_first), 4)
        self.assertEqual(short_first, short_second)

        german = [
            (1000, 2000, "Maße"),
            (2100, 3000, "Masse"),
        ]
        self.assertEqual([t for _, _, t in normalize_cue_tuples(german, duration_seconds=10, from_transcription=False)], ["Maße", "Masse"])

        punct = [
            (1000, 2000, "Fire?"),
            (2100, 3000, "Fire!"),
        ]
        for mode in (False, True):
            punct_out = normalize_cue_tuples(punct, duration_seconds=10, from_transcription=mode)
            self.assertEqual([t for _, _, t in punct_out], ["Fire?", "Fire!"])

        stutter_lines = [(1000, 3000, "no no\nno no\nno no")]
        first = normalize_cue_tuples(stutter_lines, duration_seconds=10, from_transcription=True)
        second = normalize_cue_tuples(first, duration_seconds=10, from_transcription=True)
        self.assertEqual(first, second)
        self.assertEqual(first[0][2], "no no no")

        split_stutter = [(1000, 12000, "We have a long opening line here you you\nyou you you really need to check the hallway now because it is dark.")]
        split_first = normalize_cue_tuples(split_stutter, duration_seconds=20, from_transcription=True)
        split_second = normalize_cue_tuples(split_first, duration_seconds=20, from_transcription=True)
        self.assertEqual(split_first, split_second)

        sentence = "We need to meet outside the station before it closes."
        short_repeat_split = normalize_cue_tuples([(1000, 3000, sentence + " " + sentence)], duration_seconds=10, from_transcription=True)
        self.assertEqual(len(short_repeat_split), 2)
        self.assertEqual(normalize_cue_tuples(short_repeat_split, duration_seconds=10, from_transcription=True), short_repeat_split)

        tail_packed = [
            (9998, 10000, "Alpha"),
            (9998, 10000, "Beta"),
            (9998, 10000, "Gamma"),
        ]
        packed_out = normalize_cue_tuples(tail_packed, duration_seconds=10, from_transcription=False)
        assert_invariants(packed_out, duration_seconds=10)
        joined_packed = "\n".join(t for _, _, t in packed_out)
        for token in ("Alpha", "Beta", "Gamma"):
            self.assertIn(token, joined_packed)

    def test_polish_ssa_preserves_ass_style_italics(self):
        ssa = pysubs2.SSAFile()
        flashback = pysubs2.SSAStyle(italic=True)
        ssa.styles["Flashback"] = flashback
        ssa.append(pysubs2.SSAEvent(start=1000, end=3000, text="Remember that winter.", style="Flashback"))
        ssa.append(pysubs2.SSAEvent(start=4000, end=6000, text="Flashback {\\i0}present{\\i1} memory.", style="Flashback"))
        ssa.append(pysubs2.SSAEvent(start=7000, end=9000, text="{\\b1\\i0}Plain words.", style="Flashback"))
        ssa.append(pysubs2.SSAEvent(start=10000, end=12000, text="Start {\\i0}plain{\\r} italic again.", style="Flashback"))
        polished = polish_ssa(ssa, duration_seconds=20, from_transcription=False)
        assert_invariants(polished, duration_seconds=20)
        srt = polished.to_string("srt")
        self.assertIn("<i>Remember that winter.</i>", srt)
        self.assertIn("<i>Flashback </i>present<i> memory.</i>", srt)
        self.assertIn("Plain words.", srt)
        self.assertNotIn("<i>Plain words.</i>", srt)
        self.assertIn("<i>Start </i>plain<i> italic again.</i>", srt)

    def test_clean_cue_text_drops_unbalanced_italic_tags(self):
        self.assertEqual(clean_cue_text("<i>Unclosed line"), "Unclosed line")
        self.assertEqual(clean_cue_text("Broken</i> tag"), "Broken tag")
        self.assertEqual(clean_cue_text("{\\i0}Backwards{\\i1}"), "Backwards")

    def test_spam_filter_precision_keeps_spoken_dialogue_and_drops_credits_and_subscribe_noise(self):
        for credit in [
            "www.addic7ed.com",
            "Synced by ExampleGroup, corrected by Editor\nwww.addic7ed.com",
            "::Sub Group::\n[www.italiansubs.net]",
            "Subtitles by ExampleUser\nhttp://UKsubtitles.ru",
        ]:
            with self.subTest(credit=credit):
                self.assertTrue(is_spam_cue(credit, from_transcription=False))
                self.assertTrue(is_spam_cue(credit, from_transcription=True))

        self.assertTrue(is_spam_cue("[Music]", from_transcription=True))
        self.assertTrue(is_spam_cue("♪♪", from_transcription=True))

        for preserved in [
            ("Please subscribe to our channel.", True),
            ("Please subscribe my channel", True),
            ("Inscreva-se no canal.", True),
            ("Thank you for watching.", True),
            ("Thank you for listening.", True),
            ("Obrigado por assistir.", False),
            ("Obrigado por assistir.", True),
            ("Inscreva-se no canal.", False),
            ("Silêncio!", True),
            ("Silence!", True),
            ("Music", True),
            ("Music", False),
            ("Go to example-store.com.", True),
            ("Turn off the music and listen to me.", True),
            ("No.", True),
        ]:
            text, from_trans = preserved
            with self.subTest(preserved=preserved):
                self.assertFalse(is_spam_cue(text, from_transcription=from_trans))

    def test_collapse_internal_stutter_trims_runaway_loops_only(self):
        stutter = "Ha, " * 12 + "ha!"
        collapsed = collapse_internal_stutter(stutter)
        self.assertLess(len(collapsed.split()), 6)
        self.assertEqual(collapse_internal_stutter("ha ha ha ha ha"), "ha ha ha")
        self.assertEqual(collapse_internal_stutter("No, no, no!"), "No, no, no!")

    def test_wrap_subtitle_text_balances_two_lines_and_respects_dialogue_turns(self):
        long_line = "Well, I don't think I can do anything about that time right now."
        wrapped = wrap_subtitle_text(long_line, MAX_LINE_CHARS)
        lines = wrapped.split("\n")
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertLessEqual(visible_len(line), MAX_LINE_CHARS)

        dialogue = "- Are you ready to leave?\n- Not yet, give me a second."
        self.assertEqual(wrap_subtitle_text(dialogue, MAX_LINE_CHARS), dialogue)

        italic = "{\\i1}This is a slightly longer italic narration line that needs balancing.{\\i0}"
        wrapped_italic = wrap_subtitle_text(italic, MAX_LINE_CHARS)
        self.assertTrue(wrapped_italic.startswith("{\\i1}"))
        self.assertTrue(wrapped_italic.endswith("{\\i0}"))
        for line in strip_tags(wrapped_italic).split("\n"):
            self.assertLessEqual(len(line), MAX_LINE_CHARS)

        three_lines = "First short part\nsecond short part\nthird short part."
        reflowed = wrap_subtitle_text(three_lines, MAX_LINE_CHARS)
        self.assertLessEqual(len(reflowed.split("\n")), 2)

    def test_segment_words_to_cues_preserves_native_spacing_and_recovered_windows(self):
        words = [
            SimpleNamespace(word=" Home", start=120.0, end=120.4),
            SimpleNamespace(word=" anymore.", start=120.45, end=120.9),
        ]
        seg = SimpleNamespace(start=0.0, end=133.4, text="Home anymore.", no_speech_prob=0.1, avg_logprob=-0.2, compression_ratio=2.45, words=words)
        cues = segment_words_to_cues([seg], duration_seconds=200.0)
        self.assertEqual(cues, [(120000, 120900, "Home anymore.")])

        ja_mixed_words = [
            SimpleNamespace(word="次の", start=1.0, end=1.2),
            SimpleNamespace(word="バージョン", start=1.2, end=1.4),
            SimpleNamespace(word="は", start=1.4, end=1.6),
            SimpleNamespace(word="3", start=1.6, end=1.7),
            SimpleNamespace(word="14", start=1.7, end=1.8),
            SimpleNamespace(word="です。", start=1.8, end=2.2),
        ]
        ja_seg = SimpleNamespace(start=1.0, end=2.2, text="次のバージョンは314です。", no_speech_prob=0.1, avg_logprob=-0.2, words=ja_mixed_words)
        self.assertEqual(segment_words_to_cues([ja_seg], duration_seconds=10.0), [(1000, 2200, "次のバージョンは314です。")])

        pause_words = [
            SimpleNamespace(word=" Wait", start=1.0, end=1.3),
            SimpleNamespace(word=" here.", start=1.35, end=1.6),
            SimpleNamespace(word=" We", start=3.0, end=3.2),
            SimpleNamespace(word=" go", start=3.25, end=3.4),
            SimpleNamespace(word=" now.", start=3.45, end=3.8),
        ]
        seg2 = SimpleNamespace(start=1.0, end=3.8, text="Wait here. We go now.", no_speech_prob=0.1, avg_logprob=-0.2, words=pause_words)
        cues2 = segment_words_to_cues([seg2], duration_seconds=10.0)
        self.assertEqual(cues2, [(1000, 1600, "Wait here."), (3000, 3800, "We go now.")])

        silent = SimpleNamespace(start=1.0, end=5.0, text="Noise", no_speech_prob=0.8, avg_logprob=-0.2, words=[])
        self.assertEqual(segment_words_to_cues([silent], duration_seconds=10.0), [])

    def test_repetition_preserves_spoken_repeats_and_collapses_four_plus_loops(self):
        raw = [
            (1000, 1750, "Put it down."),
            (2000, 2750, "Put it down."),
            (3000, 3750, "Put it down."),
            (10000, 11200, "Where did you put it?"),
            (121000, 122300, "Where did you put it?"),
            (140000, 141000, "Here."),
            (141150, 142150, "Here."),
            (142300, 143300, "Here."),
            (143450, 144450, "Here."),
        ]
        out = normalize_cue_tuples(raw, duration_seconds=200.0, from_transcription=True)
        assert_invariants(out, duration_seconds=200.0)
        texts = [t for _, _, t in out]
        self.assertEqual(texts.count("Put it down."), 3)
        self.assertEqual(texts.count("Where did you put it?"), 2)
        self.assertEqual(texts.count("Here."), 1)

        provider_repeats = [(i * 2000 + 1000, i * 2000 + 1700, "Get out!") for i in range(5)]
        out_provider = normalize_cue_tuples(provider_repeats, duration_seconds=30.0, from_transcription=False)
        self.assertEqual(len(out_provider), 5)

    def test_overlap_combines_simultaneous_speakers_and_distributes_multiline_clusters(self):
        simultaneous = [
            (3000, 5000, "- I found the key."),
            (3000, 5000, "- It was in the drawer."),
        ]
        out_sim = normalize_cue_tuples(simultaneous, duration_seconds=10.0, from_transcription=False)
        assert_invariants(out_sim, duration_seconds=10.0)
        self.assertEqual(len(out_sim), 1)
        self.assertIn("I found the key.", out_sim[0][2])
        self.assertIn("It was in the drawer.", out_sim[0][2])

        lead_400 = [
            (1000, 3500, "First spoken line."),
            (1400, 3200, "Second spoken line."),
        ]
        out_lead = normalize_cue_tuples(lead_400, duration_seconds=10.0, from_transcription=False)
        assert_invariants(out_lead, duration_seconds=10.0)
        for s, e, _ in out_lead:
            self.assertGreaterEqual(e - s, 500)

        four_multiline = [
            (1000, 3000, "A1\nA2"),
            (1000, 3000, "B1\nB2"),
            (1000, 3000, "C1\nC2"),
            (1000, 3000, "D1\nD2"),
        ]
        out_four = normalize_cue_tuples(four_multiline, duration_seconds=10.0, from_transcription=False)
        assert_invariants(out_four, duration_seconds=10.0)
        self.assertEqual(len(out_four), 4)
        for s, e, _ in out_four:
            self.assertGreaterEqual(e - s, 400)

    def test_polish_ssa_skips_ass_comments_and_vector_drawings(self):
        ssa = pysubs2.SSAFile()
        ssa.append(pysubs2.SSAEvent(start=1000, end=3000, text="Editor note", type="Comment"))
        ssa.append(pysubs2.SSAEvent(start=1000, end=3000, text="{\\p1}m 0 0 l 20 20 30 30{\\p0}"))
        ssa.append(pysubs2.SSAEvent(start=4000, end=6000, text="Real spoken dialogue."))
        polished = polish_ssa(ssa, duration_seconds=10.0)
        self.assertEqual(len(polished), 1)
        self.assertEqual(polished[0].plaintext, "Real spoken dialogue.")

    def test_split_self_repeating_cue_and_overlap_pairs_are_idempotent_across_srt_roundtrip(self):
        sentence = "We need to meet outside the station before it closes."
        raw = [(1000, 8000, sentence + " " + sentence)]
        first = normalize_cue_tuples(raw, duration_seconds=20.0, from_transcription=True)
        second = normalize_cue_tuples(first, duration_seconds=20.0, from_transcription=True)
        self.assertEqual(first, second)
        ssa = pysubs2.SSAFile()
        for s, e, t in first:
            ssa.append(pysubs2.SSAEvent(start=s, end=e, text=t.replace("\n", "\\N")))
        reloaded = pysubs2.SSAFile.from_string(ssa.to_string("srt"), format_="srt")
        polished_again = polish_ssa(reloaded, duration_seconds=20.0, from_transcription=True)
        self.assertEqual([(c.start, c.end, c.text) for c in polished_again], [(c.start, c.end, c.text) for c in ssa])

        stacked_pairs = [
            (1000, 3000, "LINE ONE"),
            (1000, 3000, "LINE TWO"),
            (2500, 4500, "LINE ONE"),
            (2500, 4500, "LINE TWO"),
        ]
        p1 = normalize_cue_tuples(stacked_pairs, duration_seconds=10.0, from_transcription=False)
        p2 = normalize_cue_tuples(p1, duration_seconds=10.0, from_transcription=False)
        self.assertEqual(p1, p2)

    def test_preserve_timestamps_keeps_exact_clock_while_wrapping(self):
        raw = [
            (1000, 3500, "Esta é uma tradução em português europeu que precisa de quebra equilibrada."),
            (4000, 6500, "Segunda linha\ncom três\npartes curtas."),
        ]
        out = normalize_cue_tuples(raw, duration_seconds=10.0, preserve_timestamps=True)
        self.assertEqual([(s, e) for s, e, _ in out], [(1000, 3500), (4000, 6500)])
        self.assertLessEqual(len(out[1][2].split("\n")), 2)
        assert_invariants(out, duration_seconds=10.0, preserve_timestamps=True)

    def test_assert_invariants_rejects_violations(self):
        for bad in [
            [(-1, 1000, "Negative start")],
            [(1000, 1000, "Zero duration")],
            [(1000, 2000, "A"), (1500, 2500, "Overlap")],
            [(2000, 3000, "Late"), (1000, 1500, "Early")],
            [(1000, 12000, "Too long")],
            [(1000, 2000, "   ")],
            [(1000, 2000, "Has\ttab")],
            [(1000, 5000, "Past duration")],
        ]:
            with self.assertRaises(ValueError):
                assert_invariants(bad, duration_seconds=4.0)

    def test_seeded_simulation_invariants_and_idempotence(self):
        seed = int(os.environ.get("SIM_SEED", "20261208"))
        rng = random.Random(seed)
        vocab = [
            "Hello", "world,", "we", "should", "leave", "before", "midnight.", "Wait!",
            "Não", "posso", "acreditar", "nisto.", "<i>Really?</i>", "a", "the", "and",
            "because", "something", "happened", "yesterday;", "stop", "running", "now.",
            "www.addic7ed.com", "[Music]", "Here.", "No.", "&amp;amp;amp;",
        ]
        for case in range(400):
            duration_s = rng.choice([0, 30, 120, 3600])
            count = rng.randint(0, 35)
            from_trans = rng.choice([True, False])
            cues = []
            for _ in range(count):
                s = rng.randint(-500, (duration_s * 1000 if duration_s else 120000) + 2000)
                e = s + rng.randint(-200, 18000)
                nwords = rng.randint(0, 24)
                txt = " ".join(rng.choice(vocab) for _ in range(nwords))
                if rng.random() < 0.15:
                    txt = "{\\an8}" + txt + "&amp;"
                cues.append((s, e, txt))
            first = normalize_cue_tuples(cues, duration_seconds=duration_s, from_transcription=from_trans)
            assert_invariants(first, duration_seconds=duration_s)
            second = normalize_cue_tuples(first, duration_seconds=duration_s, from_transcription=from_trans)
            self.assertEqual(first, second, f"not idempotent for SIM_SEED={seed} case={case}")


class ManagerQualityIntegrationTests(unittest.TestCase):
    setUp = fixtures.OwnershipTests.setUp

    def test_transcribe_passes_anti_hallucination_options_and_polishes(self):
        segments = [
            SimpleNamespace(
                start=c.start / 1000,
                end=c.end / 1000,
                text=c.plaintext,
                no_speech_prob=0.1,
                avg_logprob=-0.1,
                words=[],
            )
            for c in fixtures.dialogue()
        ]
        with patch.object(self.manager, "speech_model") as model:
            model.return_value.transcribe.return_value = (segments, None)
            out_path, _ = self.manager.transcribe(self.root / "audio.wav", "en", self.root, 120)
        kwargs = model.return_value.transcribe.call_args.kwargs
        self.assertTrue(kwargs["vad_filter"])
        self.assertTrue(kwargs["word_timestamps"])
        self.assertFalse(kwargs["condition_on_previous_text"])
        self.assertEqual(kwargs["hallucination_silence_threshold"], 2.0)
        self.assertEqual(kwargs["no_repeat_ngram_size"], 3)
        cues = pysubs2.SSAFile.load(str(out_path))
        assert_invariants(cues, duration_seconds=120)
        self.assertEqual(cues[0].start, 1000)
        for cue in cues:
            for line in strip_tags(cue.text.replace("\\N", "\n")).split("\n"):
                self.assertLessEqual(len(line), MAX_LINE_CHARS)

        bad_segments = [
            SimpleNamespace(
                start=c.start / 1000,
                end=c.end / 1000,
                text=(
                    f"Read 00&#58;00&#58;55,000 --&gt; 00&#58;00&#58;56,000\\NExtra line."
                    if idx == 15
                    else c.plaintext
                ),
                no_speech_prob=0.1,
                avg_logprob=-0.1,
                words=[],
            )
            for idx, c in enumerate(fixtures.dialogue())
        ]
        from manager import Review
        with patch.object(self.manager, "speech_model") as model:
            model.return_value.transcribe.return_value = (bad_segments, None)
            with self.assertRaises(Review):
                self.manager.transcribe(self.root / "audio.wav", "en", self.root, 120)

    def test_publish_verifies_reloaded_serialized_srt_and_rejects_roundtrip_corruption(self):
        candidate = self.root / "overlap.srt"
        cues = fixtures.dialogue()
        cues.insert(1, pysubs2.SSAEvent(start=2000, end=3500, text="Background overlapping caption line here."))
        cues[-1].start = 119000
        cues[-1].end = 120000
        cues.save(str(candidate), format_="srt")
        seen_by_verifier = []

        def capture_verify(ref, verified_cues, lang, work):
            seen_by_verifier.append([(c.start, c.end, c.text) for c in verified_cues])
            return {"status": "verified_samples"}

        stream = {"index": 1, "tags": {"language": "eng"}}
        with patch.object(self.manager, "verify_words", side_effect=capture_verify):
            result = self.manager.publish(self.item, self.fp, "en", candidate, {"source": "provider"}, "ref.wav", stream, 120, self.root)
        published = pysubs2.SSAFile.load(result["output"])
        assert_invariants(published, duration_seconds=120)
        self.assertEqual(len(seen_by_verifier), 1)
        self.assertEqual(seen_by_verifier[0], [(c.start, c.end, c.text) for c in published])

        escaped_tc = self.root / "escaped-tc.srt"
        tc_cues = fixtures.dialogue()
        mid_start = tc_cues[15].end + 50
        mid_end = tc_cues[16].start - 50
        s_sec, s_ms = divmod(mid_start, 1000)
        e_sec, e_ms = divmod(mid_end, 1000)
        tc_cues[15].text = (
            f"Read 00&#58;{s_sec // 60:02d}&#58;{s_sec % 60:02d},{s_ms:03d} --&gt; "
            f"00&#58;{e_sec // 60:02d}&#58;{e_sec % 60:02d},{e_ms:03d}\\NSpurious line."
        )
        tc_cues.save(str(escaped_tc), format_="srt")
        from manager import Review
        with patch.object(self.manager, "verify_words", return_value={"status": "verified_samples"}):
            with self.assertRaises(Review) as ctx:
                self.manager.publish(self.item, self.fp, "en", escaped_tc, {"source": "provider"}, "ref.wav", stream, 120, self.root)
        self.assertEqual(str(ctx.exception), "invalid_subtitle")

        shifted = self.root / "shifted-tail.srt"
        shifted_cues = fixtures.dialogue()
        for c in shifted_cues:
            c.start += 2000
            c.end += 2000
        shifted_cues[-1].start = 120025
        shifted_cues[-1].end = 121900
        shifted_cues.save(str(shifted), format_="srt")

        def shift_back(_ref, src, dst):
            loaded = pysubs2.SSAFile.load(str(src))
            for c in loaded:
                c.start = max(0, c.start - 2000)
                c.end = max(1, c.end - 2000)
            loaded.save(str(dst), format_="srt")
            return {"method": "ffsubsync_vad", "offset_seconds": -2.0, "framerate_scale": 1.0, "content_proof": False}

        verify_calls = {"n": 0}

        def verify_after_sync(ref, verified_cues, lang, work):
            verify_calls["n"] += 1
            if verify_calls["n"] == 1:
                return {"status": "mismatch"}
            return {"status": "verified_samples"}

        with patch.object(self.manager, "verify_words", side_effect=verify_after_sync), \
             patch.object(self.manager, "sync", side_effect=shift_back):
            res_shifted = self.manager.publish(self.item, self.fp, "en", shifted, {"source": "provider"}, "ref.wav", stream, 120, self.root)
        published_shifted = pysubs2.SSAFile.load(res_shifted["output"])
        self.assertEqual(len(published_shifted), len(shifted_cues))
        self.assertEqual(published_shifted[-1].start, 118025)
        self.assertGreaterEqual(published_shifted[-1].end, 119900)
        self.assertLessEqual(published_shifted[-1].end, 120000)

        with patch.object(self.manager, "verify_words", return_value={"status": "verified_samples"}), \
             patch.object(self.manager, "sync", side_effect=shift_back) as sync_mock:
            res_zero = self.manager.publish(self.item, self.fp, "en", shifted, {"source": "provider"}, "ref.wav", stream, 120, self.root)
        self.assertEqual(sync_mock.call_count, 1)
        published_zero = pysubs2.SSAFile.load(res_zero["output"])
        self.assertEqual(len(published_zero), len(shifted_cues))
        self.assertEqual(published_zero[-1].start, 118025)

        crossing = self.root / "crossing-zero.srt"
        crossing_cues = fixtures.dialogue()
        crossing_cues[0].start = 1000
        crossing_cues[0].end = 3000
        crossing_cues.save(str(crossing), format_="srt")
        ta_calls = {"n": 0}

        def verify_for_text_align(ref, verified_cues, lang, work):
            ta_calls["n"] += 1
            if ta_calls["n"] == 1:
                return {"status": "mismatch"}
            return {"status": "verified_samples"}

        def shift_across_zero(cues_to_shift, _content):
            for c in cues_to_shift:
                c.start -= 2000
                c.end -= 2000
            return {"method": "sampled_text_alignment", "offset_seconds": -2.0, "framerate_scale": 1.0, "content_proof": False}

        with patch.object(self.manager, "verify_words", side_effect=verify_for_text_align), \
             patch("manager.text_alignment", side_effect=shift_across_zero):
            res_crossing = self.manager.publish(self.item, self.fp, "en", crossing, {"source": "provider"}, "ref.wav", stream, 120, self.root)
        published_crossing = pysubs2.SSAFile.load(res_crossing["output"])
        self.assertEqual(len(published_crossing), len(crossing_cues))
        self.assertEqual(published_crossing[0].start, 0)

    def test_paid_transcription_clamps_chunk_boundary_overlaps_and_strips_loops(self):
        self.manager.cfg.update(paid_fallback=True, paid_daily_usd=2, local_transcription=False)
        chunk1_lines = []
        for i in range(15):
            chunk1_lines.append(f"{i+1}\n00:{i:02d}:05,000 --> 00:{i:02d}:08,000\nChunk one dialogue number {i} is here.\n")
        chunk1_lines.append("16\n00:19:59,000 --> 00:20:01,500\nBoundary line from chunk one.\n")
        chunk2_lines = [
            "1\n00:00:00,100 --> 00:00:02,000\nBoundary line from chunk two.\n",
            "2\n00:00:10,000 --> 00:00:11,000\nHere.\n",
            "3\n00:00:11,200 --> 00:00:12,200\nHere.\n",
            "4\n00:00:12,400 --> 00:00:13,400\nHere.\n",
            "5\n00:00:13,600 --> 00:00:14,600\nHere.\n",
            "6\n00:04:00,000 --> 00:04:03,000\nFinal real dialogue line at the end.\n",
            "7\n00:04:55,000 --> 00:04:58,000\nwww.addic7ed.com\n",
        ]
        responses = ["\n".join(chunk1_lines), "\n".join(chunk2_lines)]
        audio = {"codec_type": "audio", "index": 1, "tags": {"language": "eng"}}
        detail = {"en": {"providers": {"opensubtitlescom": "searched"}}}
        with patch("paid.Paid") as paid_cls, \
             patch("manager.run", return_value=b""), \
             patch.object(self.manager, "reference", return_value=self.root / "audio.wav"), \
             patch.object(self.manager, "verify_words", return_value={"status": "verified_samples"}):
            paid_inst = paid_cls.return_value
            paid_inst.cached.return_value = None
            paid_inst.transcribe.side_effect = responses
            result = self.manager.fallback(self.item, self.fp, [audio], 1500, "en", detail, self.root)
        self.assertIn("output", result)
        saved = pysubs2.SSAFile.load(result["output"])
        assert_invariants(saved, duration_seconds=1500)
        self.assertEqual(saved[0].start, 5000)
        self.assertLessEqual(saved[0].end, 8500)
        boundary = next(c for c in saved if "Boundary line from chunk one." in c.plaintext)
        self.assertLess(boundary.end, 1200100)
        texts = [c.plaintext for c in saved]
        self.assertNotIn("www.addic7ed.com", texts)
        self.assertEqual(texts.count("Here."), 1)

    def test_paid_transcribe_uses_zero_temperature_and_rejects_invisible_translations(self):
        from paid import Paid, PaidUnavailable
        paid = Paid(self.manager.catalogue.db, {"api_key": "unit-test-placeholder", "transcription_model": "whisper-1", "translation_model": "gpt-4o-mini"}, 2)
        audio = self.root / "clip.mp3"
        audio.write_bytes(b"mp3-bytes")
        with patch.object(paid, "post") as post:
            post.return_value.text = "1\n00:00:01,000 --> 00:00:02,000\nHello.\n\n"
            paid.transcribe(audio, 10, "en", "clip-id")
            self.assertEqual(post.call_args.kwargs["data"]["temperature"], "0")
        before_cache = self.manager.catalogue.db.execute("SELECT count(*) FROM paid_cache").fetchone()[0]
        for invisible in ["<i></i>", "\\n", "&#92;n", "&#92;<b></b>n", "&#92;<i></i>n", "&#92;<i><i></i></i>n"]:
            with patch.object(paid, "post") as post:
                post.return_value.json.return_value = {"status": "completed", "output": [{"content": [{"type": "output_text", "text": json.dumps({"translations": [{"id": 0, "text": invisible}]})}]}]}
                with self.assertRaises(PaidUnavailable):
                    paid.translate(fixtures.dialogue()[:1], "pt-PT", "")
                self.assertEqual(self.manager.catalogue.db.execute("SELECT count(*) FROM paid_cache").fetchone()[0], before_cache)
        with patch.object(paid, "post") as post:
            post.return_value.json.return_value = {"status": "completed", "output": [{"content": [{"type": "output_text", "text": json.dumps({"translations": [{"id": 0, "text": "Olá."}]})}]}]}
            paid.translate(fixtures.dialogue()[:1], "pt-PT", "")
            self.assertIn("concise and natural for subtitles", post.call_args.kwargs["json"]["input"])
            key = self.manager.catalogue.db.execute("SELECT key FROM paid_cache WHERE data LIKE '%\"0\"%'").fetchone()[0]
            self.manager.catalogue.db.execute("UPDATE paid_cache SET data=? WHERE key=?", (json.dumps({"0": "\\n"}), key))
            self.manager.catalogue.db.commit()
            repaired = paid.translate(fixtures.dialogue()[:1], "pt-PT", "")
            self.assertEqual(repaired, ["Olá."])
            self.assertEqual(post.call_count, 2)


if __name__ == "__main__":
    unittest.main()
