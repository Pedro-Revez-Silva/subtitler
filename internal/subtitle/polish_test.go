package subtitle

import (
	"math/rand"
	"strings"
	"testing"
	"time"
	"unicode/utf8"
)

func TestCleanCueTextStripsNoiseAndBalancesItalics(t *testing.T) {
	raw := "{\\an8}<font color=\"#fff\"><i>Hello &amp;amp; welcome</i></font>\\N<b>Next &quot;line&quot;</b>\x07"
	got := CleanCueText(raw)
	want := "<i>Hello & welcome</i>\nNext \"line\""
	if got != want {
		t.Fatalf("CleanCueText=%q want %q", got, want)
	}
	if CleanCueText("&amp;amp;amp;amp;amp;") != "&" {
		t.Fatalf("expected arbitrarily nested entities decoded to fixed point, got %q", CleanCueText("&amp;amp;amp;amp;amp;"))
	}
	if CleanCueText(`\n`) != "" {
		t.Fatalf("expected literal escaped newline only to clean empty, got %q", CleanCueText(`\n`))
	}
	if CleanCueText("&#92;n") != "" {
		t.Fatalf("expected entity-encoded escaped newline to clean empty, got %q", CleanCueText("&#92;n"))
	}
	if CleanCueText("&#92;<b></b>n") != "" || CleanCueText("&#92;<i></i>n") != "" || CleanCueText("&#92;<i><i></i></i>n") != "" {
		t.Fatalf("expected tag-separated escaped newline to clean empty")
	}
	if gotSemiLess := CleanCueText("&" + strings.Repeat("amp", 8) + "lt hello"); gotSemiLess != "< hello" {
		t.Fatalf("semicolonless nested entities=%q want %q", gotSemiLess, "< hello")
	}
	if gotMixed := CleanCueText("&" + strings.Repeat("amp#38", 12) + "lt hello"); gotMixed != "< hello" {
		t.Fatalf("mixed semicolonless entities=%q want %q", gotMixed, "< hello")
	}
	if gotHex := CleanCueText("&" + strings.Repeat("#x26", 6) + "lt hello"); gotHex != "< hello" {
		t.Fatalf("hex semicolonless entities=%q want %q", gotHex, "< hello")
	}
	if gotZ := CleanCueText("&#380;"); gotZ != "ż" {
		t.Fatalf("numeric entity &#380;=%q want ż", gotZ)
	}
	if gotSemi := CleanCueText("&amp" + strings.Repeat("&#59;amp", 5) + "&#59;lt&#59;b&gt;Hi&lt;/b&gt;"); gotSemi != "Hi" {
		t.Fatalf("expected entity-encoded semicolon unwrap to Hi, got %q", gotSemi)
	}
	if gotTC := CleanCueText("00&#58;00&#58;10,000 --&gt; 00&#58;00&#58;12,000"); gotTC != "00:00:10,000 -> 00:00:12,000" {
		t.Fatalf("expected SRT arrow neutralized, got %q", gotTC)
	}
	nested := "&" + strings.Repeat("amp;", 64000) + "lt;"
	start := time.Now()
	if gotNested := CleanCueText(nested + "b&gt;Hello&lt;/b&gt;"); gotNested != "Hello" {
		t.Fatalf("nested entity decode=%q want Hello", gotNested)
	}
	if time.Since(start) > 2*time.Second {
		t.Fatalf("nested entity decode took too long: %v", time.Since(start))
	}
	for _, broken := range []struct {
		in   string
		want string
	}{
		{"", ""},
		{"<i>Unclosed", "Unclosed"},
		{"Closed</i> first", "Closed first"},
		{"</i>Backwards<i>", "Backwards"},
		{"<i>   </i>", ""},
		{"<i>Nested <i>italics</i> ok</i>", "<i>Nested <i>italics</i> ok</i>"},
	} {
		if got := CleanCueText(broken.in); got != broken.want {
			t.Fatalf("CleanCueText(%q)=%q want %q", broken.in, got, broken.want)
		}
	}
}

func TestWrapTextBalancesLinesAndPreservesDialogueAndItalics(t *testing.T) {
	if got := WrapText("", 42); got != "" {
		t.Fatalf("expected empty wrap, got %q", got)
	}
	if got := WrapText("   \n  ", 0); got != "" {
		t.Fatalf("expected empty whitespace wrap, got %q", got)
	}
	if got := WrapText("SupercalifragilisticexpialidociousSupercalifragilistic", 42); got != "SupercalifragilisticexpialidociousSupercalifragilistic" {
		t.Fatalf("unexpected single long word wrap %q", got)
	}

	longLine := "Well, I don't think I can do anything about that time right now."
	wrapped := WrapText(longLine, MaxLineChars)
	lines := strings.Split(wrapped, "\n")
	if len(lines) != 2 {
		t.Fatalf("expected 2 lines, got %d: %q", len(lines), wrapped)
	}
	for _, line := range lines {
		if utf8.RuneCountInString(line) > MaxLineChars {
			t.Fatalf("line exceeds %d runes: %q", MaxLineChars, line)
		}
	}

	dialogue := "- Are you ready to leave?\n- Not yet, give me a second."
	if got := WrapText(dialogue, MaxLineChars); got != dialogue {
		t.Fatalf("expected dialogue turns preserved, got %q", got)
	}

	italic := "<i>This is a slightly longer italic narration line that needs balancing.</i>"
	wrappedItalic := WrapText(italic, MaxLineChars)
	if !strings.HasPrefix(wrappedItalic, "<i>") || !strings.HasSuffix(wrappedItalic, "</i>") {
		t.Fatalf("expected whole italics preserved, got %q", wrappedItalic)
	}
	for _, line := range strings.Split(stripSubtitleTags(wrappedItalic), "\n") {
		if utf8.RuneCountInString(line) > MaxLineChars {
			t.Fatalf("italic line exceeds %d: %q", MaxLineChars, line)
		}
	}

	threeLines := "First short part\nsecond short part\nthird short part."
	reflowed := WrapText(threeLines, MaxLineChars)
	if len(strings.Split(reflowed, "\n")) > 2 {
		t.Fatalf("expected <=2 lines, got %q", reflowed)
	}

	veryLong := "One two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty."
	multi := WrapText(veryLong, MaxLineChars)
	if len(strings.Split(multi, "\n")) < 3 {
		t.Fatalf("expected multi-line wrap for very long text, got %q", multi)
	}

	dangling := WrapText("We quietly entered a bright warm peaceful hall", MaxLineChars)
	if strings.HasSuffix(strings.Split(dangling, "\n")[0], " a") {
		t.Fatalf("expected wrap to avoid dangling article 'a', got %q", dangling)
	}

	exactBoundary := WrapText("alpha beta gamma delta epsilon zeta theta. omega12345678901234567890123456789", MaxLineChars)
	boundaryLines := strings.Split(exactBoundary, "\n")
	if len(boundaryLines) != 2 || utf8.RuneCountInString(boundaryLines[0]) != MaxLineChars {
		t.Fatalf("expected exact 42-char first line split, got %q (len=%d)", exactBoundary, utf8.RuneCountInString(boundaryLines[0]))
	}
}

func TestNormalizeCuesRemovesSpamLoopsOverlapsAndStutters(t *testing.T) {
	input := []Cue{
		{StartMS: -300, EndMS: 400, Text: "Quick flash."},
		{StartMS: 2000, EndMS: 68000, Text: "I can do that."},
		{StartMS: 10000, EndMS: 11000, Text: "Here."},
		{StartMS: 11150, EndMS: 12150, Text: "Here."},
		{StartMS: 12300, EndMS: 13300, Text: "Here."},
		{StartMS: 13450, EndMS: 14450, Text: "Here."},
		{StartMS: 14600, EndMS: 15600, Text: "Here."},
		{StartMS: 18000, EndMS: 19000, Text: "www.addic7ed.com"},
		{StartMS: 19200, EndMS: 20000, Text: "Synced by ExampleGroup\nwww.addic7ed.com"},
		{StartMS: 20200, EndMS: 21000, Text: "Silêncio!"},
		{StartMS: 21200, EndMS: 22000, Text: "[Music]"},
		{StartMS: 22200, EndMS: 23000, Text: "Obrigado por assistir!"},
		{StartMS: 24000, EndMS: 28000, Text: "Overlap A."},
		{StartMS: 26000, EndMS: 29000, Text: "Overlap B."},
		{StartMS: 30000, EndMS: 32000, Text: "Ha, ha, ha, ha, ha, ha, ha, ha, ha, ha!"},
		{StartMS: 34000, EndMS: 35000, Text: "No."},
		{StartMS: 36000, EndMS: 37000, Text: "No."},
		{StartMS: 38000, EndMS: 39000, Text: "No."},
		{StartMS: 40000, EndMS: 45500, Text: "<i>This is an extremely long italic sentence that definitely needs to be split into two well-paced sequential subtitle cues.</i>"},
		{StartMS: 46000, EndMS: 47000, Text: "Go to example-store.com."},
		{StartMS: 48000, EndMS: 48500, Text: "Echo."},
		{StartMS: 48550, EndMS: 49200, Text: "Echo."},
		{StartMS: 50000, EndMS: 50000, Text: "Zero duration"},
		{StartMS: 58000, EndMS: 59500, Text: "Please subscribe to our channel."},
	}

	got := NormalizeCues(input, 60_000)
	if err := ValidateInvariants(got, 60_000); err != nil {
		t.Fatalf("invariants violated: %v", err)
	}
	second := NormalizeCues(got, 60_000)
	if len(got) != len(second) {
		t.Fatalf("not idempotent: len %d vs %d", len(got), len(second))
	}
	for i := range got {
		if got[i] != second[i] {
			t.Fatalf("not idempotent at %d: %#v vs %#v", i, got[i], second[i])
		}
	}

	noCount := 0
	hereCount := 0
	echoCount := 0
	foundSiteDialogue := false
	foundSilencio := false
	foundMidOutro := false
	foundSubscribeDialogue := false
	for _, cue := range got {
		if cue.Text == "No." {
			noCount++
		}
		if cue.Text == "Here." {
			hereCount++
		}
		if cue.Text == "Echo." {
			echoCount++
		}
		if strings.Contains(cue.Text, "example-store.com") {
			foundSiteDialogue = true
		}
		if cue.Text == "Silêncio!" {
			foundSilencio = true
		}
		if cue.Text == "Obrigado por assistir!" {
			foundMidOutro = true
		}
		if cue.Text == "Please subscribe to our channel." {
			foundSubscribeDialogue = true
		}
		if strings.Contains(cue.Text, "addic7ed") || cue.Text == "[Music]" {
			t.Fatalf("spam cue leaked through: %#v", cue)
		}
	}
	if noCount != 3 {
		t.Fatalf("expected 3 legitimate No. cues, got %d", noCount)
	}
	if hereCount != 1 {
		t.Fatalf("expected runaway Here. loop collapsed to 1, got %d", hereCount)
	}
	if echoCount != 1 {
		t.Fatalf("expected touching Echo. duplicate merged to 1, got %d", echoCount)
	}
	if !foundSiteDialogue || !foundSilencio || !foundMidOutro || !foundSubscribeDialogue {
		t.Fatalf("expected spoken dialogue preserved: site=%v silencio=%v midOutro=%v subscribe=%v", foundSiteDialogue, foundSilencio, foundMidOutro, foundSubscribeDialogue)
	}
	if got[0].EndMS-got[0].StartMS < MinCueDurationMS {
		t.Fatalf("expected ultra-short flash extended to >=%dms, got %dms", MinCueDurationMS, got[0].EndMS-got[0].StartMS)
	}
}

func TestNormalizeCuesPreservesTimeSeparatedRepeatsSimultaneousSpeakersAndSplitIdempotence(t *testing.T) {
	separated := NormalizeCues([]Cue{
		{StartMS: 1000, EndMS: 2200, Text: "Where did you put it?"},
		{StartMS: 121000, EndMS: 122300, Text: "Where did you put it?"},
	}, 200_000)
	if len(separated) != 2 {
		t.Fatalf("expected time-separated repeats preserved, got %#v", separated)
	}

	threeSpoken := NormalizeCues([]Cue{
		{StartMS: 1000, EndMS: 1750, Text: "Put it down."},
		{StartMS: 2000, EndMS: 2750, Text: "Put it down."},
		{StartMS: 3000, EndMS: 3750, Text: "Put it down."},
	}, 10_000)
	if len(threeSpoken) != 3 {
		t.Fatalf("expected 3 separately timed spoken cues preserved, got %#v", threeSpoken)
	}

	simultaneous := NormalizeCues([]Cue{
		{StartMS: 3000, EndMS: 5000, Text: "- I found the key."},
		{StartMS: 3000, EndMS: 5000, Text: "- It was in the drawer."},
	}, 10_000)
	if len(simultaneous) != 1 || !strings.Contains(simultaneous[0].Text, "I found the key.") || !strings.Contains(simultaneous[0].Text, "It was in the drawer.") {
		t.Fatalf("expected simultaneous speakers combined, got %#v", simultaneous)
	}

	tightLead := NormalizeCues([]Cue{
		{StartMS: 1000, EndMS: 3500, Text: "First spoken line."},
		{StartMS: 1400, EndMS: 3200, Text: "Second spoken line."},
	}, 10_000)
	for _, cue := range tightLead {
		if cue.EndMS-cue.StartMS < 500 {
			t.Fatalf("unexpected short flash from 400ms overlap: %#v", tightLead)
		}
	}

	fourMultiline := NormalizeCues([]Cue{
		{StartMS: 1000, EndMS: 3000, Text: "A1\nA2"},
		{StartMS: 1000, EndMS: 3000, Text: "B1\nB2"},
		{StartMS: 1000, EndMS: 3000, Text: "C1\nC2"},
		{StartMS: 1000, EndMS: 3000, Text: "D1\nD2"},
	}, 10_000)
	if len(fourMultiline) != 4 {
		t.Fatalf("expected all 4 simultaneous multiline cues preserved evenly, got %#v", fourMultiline)
	}
	for _, cue := range fourMultiline {
		if cue.EndMS-cue.StartMS < 400 {
			t.Fatalf("expected even >=400ms slices for 4 cues in 2000ms, got %#v", fourMultiline)
		}
	}

	sentence := "We need to meet outside the station before it closes."
	first := NormalizeCues([]Cue{{StartMS: 1000, EndMS: 8000, Text: sentence + " " + sentence}}, 20_000)
	second := NormalizeCues(first, 20_000)
	if len(first) != len(second) {
		t.Fatalf("split self-repeating cue not idempotent: %#v vs %#v", first, second)
	}
	for i := range first {
		if first[i] != second[i] {
			t.Fatalf("split self-repeating cue diverged at %d: %#v vs %#v", i, first[i], second[i])
		}
	}
	shortRepeat := NormalizeCues([]Cue{{StartMS: 1000, EndMS: 3000, Text: sentence + " " + sentence}}, 10_000)
	shortRepeat2 := NormalizeCues(shortRepeat, 10_000)
	if len(shortRepeat) != 2 || len(shortRepeat2) != 2 {
		t.Fatalf("expected 2s repeated-sentence cue split into 2 preserved halves, got %#v vs %#v", shortRepeat, shortRepeat2)
	}

	clusterWithInner := NormalizeCues([]Cue{
		{StartMS: 1000, EndMS: 6000, Text: "Line A1\nLine A2"},
		{StartMS: 1100, EndMS: 6000, Text: "Line B1\nLine B2"},
		{StartMS: 1200, EndMS: 6000, Text: "Line C1\nLine C2"},
		{StartMS: 2000, EndMS: 2350, Text: "Wait!"},
	}, 20_000)
	if len(clusterWithInner) != 4 || clusterWithInner[3].Text != "Wait!" {
		t.Fatalf("expected Wait! preserved after multiline overlap cluster, got %#v", clusterWithInner)
	}

	spacedFour := NormalizeCues([]Cue{
		{StartMS: 1000, EndMS: 5000, Text: "Get down!"},
		{StartMS: 6000, EndMS: 10000, Text: "Get down!"},
		{StartMS: 11000, EndMS: 15000, Text: "Get down!"},
		{StartMS: 16000, EndMS: 20000, Text: "Get down!"},
	}, 30_000)
	if len(spacedFour) != 4 {
		t.Fatalf("expected 4 four-second utterances spaced 5s apart preserved, got %#v", spacedFour)
	}

	shortLoopGap := NormalizeCues([]Cue{
		{StartMS: 1000, EndMS: 1300, Text: "Here."},
		{StartMS: 1800, EndMS: 2100, Text: "Here."},
		{StartMS: 2600, EndMS: 2900, Text: "Here."},
		{StartMS: 3400, EndMS: 3700, Text: "Here."},
	}, 10_000)
	shortLoopGap2 := NormalizeCues(shortLoopGap, 10_000)
	if len(shortLoopGap) != 4 || len(shortLoopGap2) != 4 {
		t.Fatalf("expected extended identical cues to stay idempotent at 4, got %#v vs %#v", shortLoopGap, shortLoopGap2)
	}
	for i := range shortLoopGap {
		if shortLoopGap[i] != shortLoopGap2[i] {
			t.Fatalf("short loop gap diverged at %d: %#v vs %#v", i, shortLoopGap[i], shortLoopGap2[i])
		}
	}

	germanPair := NormalizeCues([]Cue{
		{StartMS: 1000, EndMS: 2000, Text: "Maße"},
		{StartMS: 2100, EndMS: 3000, Text: "Masse"},
	}, 10_000)
	if len(germanPair) != 2 || germanPair[0].Text != "Maße" || germanPair[1].Text != "Masse" {
		t.Fatalf("expected Maße and Masse preserved separately, got %#v", germanPair)
	}

	punctPair := NormalizeCues([]Cue{
		{StartMS: 1000, EndMS: 2000, Text: "Fire?"},
		{StartMS: 2100, EndMS: 3000, Text: "Fire!"},
	}, 10_000)
	if len(punctPair) != 2 || punctPair[0].Text != "Fire?" || punctPair[1].Text != "Fire!" {
		t.Fatalf("expected Fire? and Fire! preserved separately, got %#v", punctPair)
	}

	stutterThreeLines := NormalizeCues([]Cue{{StartMS: 1000, EndMS: 3000, Text: "no no\nno no\nno no"}}, 10_000)
	stutterSecond := NormalizeCues(stutterThreeLines, 10_000)
	if len(stutterThreeLines) != 1 || stutterThreeLines[0].Text != "no no no" || stutterSecond[0] != stutterThreeLines[0] {
		t.Fatalf("expected 3-line stutter stabilized on first pass, got %#v vs %#v", stutterThreeLines, stutterSecond)
	}

	splitStutter := NormalizeCues([]Cue{{StartMS: 1000, EndMS: 12000, Text: "We have a long opening line here you you\nyou you you really need to check the hallway now because it is dark."}}, 20_000)
	splitStutterSecond := NormalizeCues(splitStutter, 20_000)
	if len(splitStutter) != len(splitStutterSecond) {
		t.Fatalf("split stutter cue not idempotent: %#v vs %#v", splitStutter, splitStutterSecond)
	}
	for i := range splitStutter {
		if splitStutter[i] != splitStutterSecond[i] {
			t.Fatalf("split stutter diverged at %d: %#v vs %#v", i, splitStutter[i], splitStutterSecond[i])
		}
	}

	tailPacked := NormalizeCues([]Cue{
		{StartMS: 9998, EndMS: 10000, Text: "Alpha"},
		{StartMS: 9998, EndMS: 10000, Text: "Beta"},
		{StartMS: 9998, EndMS: 10000, Text: "Gamma"},
	}, 10_000)
	if err := ValidateInvariants(tailPacked, 10_000); err != nil {
		t.Fatalf("packed tail violated invariants: %v", err)
	}
	var joinedTail strings.Builder
	for _, c := range tailPacked {
		joinedTail.WriteString(c.Text)
		joinedTail.WriteByte('\n')
	}
	for _, tok := range []string{"Alpha", "Beta", "Gamma"} {
		if !strings.Contains(joinedTail.String(), tok) {
			t.Fatalf("expected %q preserved in packed tail %#v", tok, tailPacked)
		}
	}
}

func TestNormalizeCuesHandlesSameStartAndPartialInlineItalicSplit(t *testing.T) {
	input := []Cue{
		{StartMS: 1000, EndMS: 2000, Text: "Same start A."},
		{StartMS: 1000, EndMS: 2000, Text: "Same start B."},
		{StartMS: 3000, EndMS: 3020, Text: "Tight A."},
		{StartMS: 3010, EndMS: 4000, Text: "Tight B."},
		{StartMS: 5000, EndMS: 10500, Text: "<i>This inline italic narration runs across the middle of a very long sentence</i> and continues afterward with normal dialogue words."},
	}
	got := NormalizeCues(input, 20_000)
	if err := ValidateInvariants(got, 20_000); err != nil {
		t.Fatalf("invariants violated: %v", err)
	}
	for _, cue := range got {
		if strings.Count(cue.Text, "<i>") != strings.Count(cue.Text, "</i>") {
			t.Fatalf("unbalanced italics after split: %q", cue.Text)
		}
	}
}

func TestPolishTranslatedCuesPreservesTimestampsAndWraps(t *testing.T) {
	input := []Cue{
		{Index: 1, StartMS: 1000, EndMS: 3500, Text: "Esta é uma tradução em português europeu que precisa de quebra equilibrada."},
		{Index: 2, StartMS: 4000, EndMS: 6000, Text: "   "},
	}
	got := PolishTranslatedCues(input)
	if len(got) != 2 {
		t.Fatalf("expected 2 cues, got %d", len(got))
	}
	if got[0].StartMS != 1000 || got[0].EndMS != 3500 || got[1].StartMS != 4000 || got[1].EndMS != 6000 {
		t.Fatalf("timestamps changed: %#v", got)
	}
	lines := strings.Split(got[0].Text, "\n")
	if len(lines) != 2 {
		t.Fatalf("expected wrapped 2 lines, got %q", got[0].Text)
	}
	for _, line := range lines {
		if utf8.RuneCountInString(line) > MaxLineChars {
			t.Fatalf("line exceeds %d runes: %q", MaxLineChars, line)
		}
	}
}

func TestValidateInvariantsRejectsAllViolations(t *testing.T) {
	cases := []struct {
		name     string
		cues     []Cue
		duration int
	}{
		{"negative start", []Cue{{StartMS: -1, EndMS: 1000, Text: "hi"}}, 5000},
		{"zero duration", []Cue{{StartMS: 1000, EndMS: 1000, Text: "hi"}}, 5000},
		{"exceeds duration", []Cue{{StartMS: 1000, EndMS: 6000, Text: "hi"}}, 5000},
		{"unordered", []Cue{{StartMS: 2000, EndMS: 3000, Text: "a"}, {StartMS: 1000, EndMS: 1500, Text: "b"}}, 5000},
		{"overlap", []Cue{{StartMS: 1000, EndMS: 2500, Text: "a"}, {StartMS: 2000, EndMS: 3000, Text: "b"}}, 5000},
		{"too long", []Cue{{StartMS: 1000, EndMS: 9000, Text: "a"}}, 15000},
		{"empty text", []Cue{{StartMS: 1000, EndMS: 2000, Text: "<i> </i>"}}, 5000},
		{"raw tab", []Cue{{StartMS: 1000, EndMS: 2000, Text: "a\tb"}}, 5000},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			if err := ValidateInvariants(tc.cues, tc.duration); err == nil {
				t.Fatalf("expected invariant error for %s", tc.name)
			}
		})
	}
}

func TestNormalizeCuesSeededPropertyInvariantsAndIdempotence(t *testing.T) {
	rng := rand.New(rand.NewSource(20261208))
	vocab := []string{
		"Hello", "world,", "we", "should", "leave", "before", "midnight.", "Wait!",
		"Não", "posso", "acreditar", "nisto.", "<i>Really?</i>", "a", "the", "and",
		"because", "something", "happened", "yesterday;", "stop", "running", "now.",
		"www.addic7ed.com", "Music", "Here.", "No.",
	}
	durations := []int{0, 30_000, 120_000, 3_600_000}
	for trial := 0; trial < 400; trial++ {
		durationMS := durations[rng.Intn(len(durations))]
		count := rng.Intn(35)
		cues := make([]Cue, 0, count)
		maxStart := 120_000
		if durationMS > 0 {
			maxStart = durationMS
		}
		for i := 0; i < count; i++ {
			s := rng.Intn(maxStart+2500) - 500
			e := s + rng.Intn(18_200) - 200
			nwords := rng.Intn(24)
			parts := make([]string, nwords)
			for j := range parts {
				parts[j] = vocab[rng.Intn(len(vocab))]
			}
			txt := strings.Join(parts, " ")
			if rng.Intn(6) == 0 {
				txt = "{\\an8}" + txt + "&amp;"
			}
			cues = append(cues, Cue{StartMS: s, EndMS: e, Text: txt})
		}
		first := NormalizeCues(cues, durationMS)
		if err := ValidateInvariants(first, durationMS); err != nil {
			t.Fatalf("trial %d invariants failed: %v", trial, err)
		}
		second := NormalizeCues(first, durationMS)
		if len(first) != len(second) {
			t.Fatalf("trial %d not idempotent: %d vs %d", trial, len(first), len(second))
		}
		for i := range first {
			if first[i] != second[i] {
				t.Fatalf("trial %d cue %d not idempotent: %#v vs %#v", trial, i, first[i], second[i])
			}
		}
	}
}

func FuzzNormalizeCuesInvariants(f *testing.F) {
	f.Add(0, 1000, 2000, "Hello world", 1500, 9500, "Second line overlapping")
	f.Add(10000, -50, 12000, "<i>Very long text that exceeds eighty four characters easily when repeated enough times here and now.</i>", 500, 600, "Flash.")
	f.Fuzz(func(t *testing.T, durationMS, s1, e1 int, t1 string, s2, e2 int, t2 string) {
		if durationMS < 0 {
			durationMS = 0
		}
		if durationMS > 10_000_000 {
			durationMS = 10_000_000
		}
		clamp := func(v int) int {
			if v < -100_000 {
				return -100_000
			}
			if v > 10_000_000 {
				return 10_000_000
			}
			return v
		}
		cues := []Cue{
			{StartMS: clamp(s1), EndMS: clamp(e1), Text: t1},
			{StartMS: clamp(s2), EndMS: clamp(e2), Text: t2},
		}
		first := NormalizeCues(cues, durationMS)
		if err := ValidateInvariants(first, durationMS); err != nil {
			t.Fatalf("invariants violated: %v", err)
		}
		second := NormalizeCues(first, durationMS)
		if len(first) != len(second) {
			t.Fatalf("not idempotent: %#v vs %#v", first, second)
		}
		for i := range first {
			if first[i] != second[i] {
				t.Fatalf("not idempotent at %d: %#v vs %#v", i, first[i], second[i])
			}
		}
	})
}

func FuzzParseFormatSRT(f *testing.F) {
	f.Add("1\n00:00:01,000 --> 00:00:02,500\nHello.\n\n2\n00:00:03,000 --> 00:00:04,500\nWorld.\n\n")
	f.Fuzz(func(t *testing.T, data string) {
		cues, err := ParseSRT(data)
		if err != nil {
			return
		}
		formatted := FormatSRT(cues)
		reparsed, err := ParseSRT(formatted)
		if err != nil {
			t.Fatalf("failed to reparse formatted SRT: %v", err)
		}
		if again := FormatSRT(reparsed); again != formatted {
			t.Fatalf("FormatSRT not idempotent:\nfirst:\n%s\nsecond:\n%s", formatted, again)
		}
	})
}
