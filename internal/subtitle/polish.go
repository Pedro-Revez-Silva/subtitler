package subtitle

import (
	"fmt"
	"html"
	"math"
	"regexp"
	"sort"
	"strings"
	"unicode"
	"unicode/utf8"
)

const (
	MaxLineChars          = 42
	DialogueMaxLineChars  = 48
	MaxCueChars           = 84
	MinCueDurationMS      = 800
	MaxCueDurationMS      = 7000
	MinCueGapMS           = 40
	DuplicateMergeGapMS   = 150
	MaxLoopGapMS          = 250
	SimultaneousOverlapMS = 600
	TargetCPS             = 21.0
)

var (
	assTagRE          = regexp.MustCompile(`\{[^}]*\}`)
	htmlItalicOpenRE  = regexp.MustCompile(`(?i)<i\b[^>]*>`)
	htmlItalicCloseRE = regexp.MustCompile(`(?i)</i\s*>`)
	htmlOtherTagRE    = regexp.MustCompile(`(?i)</?(?:font|b|u|s|span|div|br)\b[^>]*>`)
	htmlAnyTagRE      = regexp.MustCompile(`<[^>]+>`)
	multiSpaceRE      = regexp.MustCompile(`[ \t\x{00a0}]+`)
	dialogueLineRE    = regexp.MustCompile(`^[-–—]\s*\S`)
	urlOnlyRE         = regexp.MustCompile(`(?i)^(?:https?://|www\.)\S+$`)
	creditLineRE      = regexp.MustCompile(`(?i)^[\W_]*(?:synced|sync|corrected|resync(?:ed)?|encoded|ripped|subtitles?|captions?|transcript|transcribed|translated|legendas?|legendado|traduzido|tradu[çc][ãa]o|revis[ãa]o)(?:\s*(?:&|and|e|\+|/)\s*(?:corrected|synced|timed|edited|reviewed|revisado|revis[ãa]o|sincronizad[oa]))?\s*(?:by|por|:)\s+.+$`)
	subtitleSiteRE    = regexp.MustCompile(`(?i)(?:addic7ed\.com|opensubtitles\.(?:org|com)|subscene\.com|italiansubs\.net|uksubtitles\.ru|yifysubtitles\.[a-z]+|podnapisi\.net|tvsubtitles\.net|legendas\.tv|pipocas\.tv|amara\.org|subdivx\.com|tusubtitulo\.com)`)
	bracketedNoiseRE  = regexp.MustCompile(`(?i)^[\[\(]\s*(?:music|m[úu]sica|applause|aplausos|silence|sil[êe]ncio)\s*[\]\)]$`)
	wordTokenRE       = regexp.MustCompile(`[\p{L}\p{N}]+`)
)

var danglingEndWords = map[string]bool{
	"a": true, "an": true, "the": true, "to": true, "of": true, "in": true, "on": true, "at": true,
	"for": true, "by": true, "with": true, "from": true, "my": true, "your": true, "his": true,
	"her": true, "our": true, "their": true, "its": true, "this": true, "that": true, "these": true, "those": true,
	"o": true, "os": true, "as": true, "um": true, "uma": true, "uns": true, "umas": true,
	"de": true, "do": true, "da": true, "dos": true, "das": true, "em": true, "no": true, "na": true,
	"nos": true, "nas": true, "ao": true, "à": true, "aos": true, "às": true, "por": true,
	"pelo": true, "pela": true, "pelos": true, "pelas": true, "sem": true, "sob": true,
}

var breakBeforeWords = map[string]bool{
	"and": true, "but": true, "or": true, "so": true, "because": true, "when": true, "while": true,
	"if": true, "that": true, "which": true, "where": true, "until": true, "unless": true,
	"though": true, "although": true, "before": true, "after": true, "since": true,
	"e": true, "mas": true, "ou": true, "porque": true, "quando": true, "se": true, "que": true,
	"onde": true, "para": true, "com": true, "como": true, "então": true, "porém": true, "contudo": true,
}

func stripSubtitleTags(text string) string {
	value := assTagRE.ReplaceAllString(text, "")
	return htmlAnyTagRE.ReplaceAllString(value, "")
}

func visibleRuneCount(text string) int {
	return utf8.RuneCountInString(stripSubtitleTags(text))
}

func normalizeCompareText(text string) string {
	plain := strings.ToLower(stripSubtitleTags(strings.ReplaceAll(text, "\n", " ")))
	return strings.TrimSpace(multiSpaceRE.ReplaceAllString(plain, " "))
}

func stripControlChars(text string) string {
	var b strings.Builder
	b.Grow(len(text))
	for _, r := range text {
		if r == '\n' || r == '\t' || (!unicode.IsControl(r) && r != 0x7f) {
			b.WriteRune(r)
		}
	}
	return b.String()
}

func balanceItalicTags(text string) string {
	opens := strings.Count(text, "<i>")
	closes := strings.Count(text, "</i>")
	if opens == 0 && closes == 0 {
		return text
	}
	if opens != closes {
		return strings.ReplaceAll(strings.ReplaceAll(text, "<i>", ""), "</i>", "")
	}
	depth := 0
	for i := range len(text) {
		if strings.HasPrefix(text[i:], "<i>") {
			depth++
		} else if strings.HasPrefix(text[i:], "</i>") {
			depth--
			if depth < 0 {
				return strings.ReplaceAll(strings.ReplaceAll(text, "<i>", ""), "</i>", "")
			}
		}
	}
	if depth != 0 {
		return strings.ReplaceAll(strings.ReplaceAll(text, "<i>", ""), "</i>", "")
	}
	return text
}

func unescapeStack(value string) string {
	if !strings.ContainsRune(value, '&') {
		return value
	}
	out := make([]byte, 0, len(value))
	amps := make([]int, 0, 8)
	for i := range len(value) {
		ch := value[i]
		if ch == '&' {
			amps = append(amps, len(out))
			out = append(out, ch)
		} else if ch == ';' {
			out = append(out, ch)
			for len(amps) > 0 {
				start := amps[len(amps)-1]
				if len(out)-start > 40 {
					amps = amps[:0]
					break
				}
				candidate := string(out[start:])
				decoded := html.UnescapeString(candidate)
				if decoded == candidate {
					amps = amps[:0]
					break
				}
				amps = amps[:len(amps)-1]
				out = out[:start]
				for j := range len(decoded) {
					if decoded[j] == '&' {
						amps = append(amps, len(out))
					}
					out = append(out, decoded[j])
				}
				if len(out) == 0 || out[len(out)-1] != ';' {
					break
				}
			}
		} else {
			if ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r' || ch == '<' || ch == '>' {
				amps = amps[:0]
			}
			out = append(out, ch)
		}
	}
	return string(out)
}

func isASCIIDigit(b byte) bool {
	return b >= '0' && b <= '9'
}

func isASCIIHex(b byte) bool {
	return isASCIIDigit(b) || (b >= 'a' && b <= 'f') || (b >= 'A' && b <= 'F')
}

func collapseAmpChains(value string) string {
	if !strings.ContainsRune(value, '&') {
		return value
	}
	var b strings.Builder
	b.Grow(len(value))
	for i := 0; i < len(value); {
		if value[i] != '&' {
			b.WriteByte(value[i])
			i++
			continue
		}
		b.WriteByte('&')
		j := i + 1
		for j < len(value) {
			if strings.HasPrefix(value[j:], "amp") || strings.HasPrefix(value[j:], "AMP") {
				j += 3
				if j < len(value) && value[j] == ';' {
					j++
				}
				continue
			}
			if value[j] == '#' {
				k := j + 1
				if k < len(value) && (value[k] == 'x' || value[k] == 'X') {
					k++
					for k < len(value) && value[k] == '0' {
						k++
					}
					if strings.HasPrefix(value[k:], "26") && (k+2 == len(value) || !isASCIIHex(value[k+2])) {
						j = k + 2
						if j < len(value) && value[j] == ';' {
							j++
						}
						continue
					}
				} else {
					for k < len(value) && value[k] == '0' {
						k++
					}
					if strings.HasPrefix(value[k:], "38") && (k+2 == len(value) || !isASCIIDigit(value[k+2])) {
						j = k + 2
						if j < len(value) && value[j] == ';' {
							j++
						}
						continue
					}
				}
			}
			break
		}
		i = j
	}
	return b.String()
}

func unescapeStable(value string) string {
	for range 4 {
		stacked := unescapeStack(value)
		decoded := html.UnescapeString(collapseAmpChains(stacked))
		if decoded == value {
			return decoded
		}
		value = decoded
	}
	return value
}

func CleanCueText(text string) string {
	if text == "" {
		return ""
	}
	value := unescapeStable(text)
	value = htmlItalicOpenRE.ReplaceAllString(value, "<i>")
	value = htmlItalicCloseRE.ReplaceAllString(value, "</i>")
	value = htmlOtherTagRE.ReplaceAllString(value, "")
	value = assTagRE.ReplaceAllString(value, "")
	value = balanceItalicTags(value)
	for strings.Contains(value, "<i></i>") {
		value = strings.ReplaceAll(value, "<i></i>", "")
	}
	value = strings.ReplaceAll(value, "\r\n", "\n")
	value = strings.ReplaceAll(value, "\r", "\n")
	value = strings.ReplaceAll(value, `\N`, "\n")
	value = strings.ReplaceAll(value, `\n`, "\n")
	value = strings.ReplaceAll(value, `\h`, " ")
	value = stripControlChars(value)
	rawLines := strings.Split(value, "\n")
	lines := make([]string, 0, len(rawLines))
	for _, rawLine := range rawLines {
		cleaned := strings.ReplaceAll(strings.TrimSpace(multiSpaceRE.ReplaceAllString(rawLine, " ")), "-->", "->")
		if cleaned != "" && strings.TrimSpace(stripSubtitleTags(cleaned)) != "" {
			lines = append(lines, cleaned)
		}
	}
	return strings.Join(lines, "\n")
}

func isSpamCueText(text string, fromTranscription bool) bool {
	plain := strings.TrimSpace(stripSubtitleTags(text))
	if plain == "" {
		return true
	}
	rawLines := strings.Split(plain, "\n")
	lines := make([]string, 0, len(rawLines))
	for _, line := range rawLines {
		trimmed := strings.TrimSpace(line)
		if trimmed != "" {
			lines = append(lines, trimmed)
		}
	}
	if len(lines) == 0 {
		return true
	}
	if subtitleSiteRE.MatchString(plain) {
		return true
	}
	allCredits := true
	for _, line := range lines {
		if !urlOnlyRE.MatchString(line) && !creditLineRE.MatchString(line) {
			allCredits = false
			break
		}
	}
	if allCredits {
		return true
	}
	if !fromTranscription {
		return false
	}
	joined := strings.Join(lines, " ")
	if bracketedNoiseRE.MatchString(joined) {
		return true
	}
	stripped := strings.TrimFunc(joined, func(r rune) bool {
		return !unicode.IsLetter(r) && !unicode.IsDigit(r)
	})
	return stripped == ""
}

func collapseInternalStutter(text string) string {
	if text == "" {
		return ""
	}
	lines := strings.Split(text, "\n")
	out := make([]string, 0, len(lines))
	for _, line := range lines {
		tokens := strings.Split(line, " ")
		changed := true
		for changed && len(tokens) >= 5 {
			changed = false
			for size := 1; size <= 3; size++ {
				if len(tokens) < size*5 {
					continue
				}
				result := make([]string, 0, len(tokens))
				idx := 0
				for idx < len(tokens) {
					if idx+size > len(tokens) {
						result = append(result, tokens[idx:]...)
						break
					}
					unitNorm := normalizedTokens(tokens[idx : idx+size])
					if !hasNonEmptyToken(unitNorm) {
						result = append(result, tokens[idx:idx+size]...)
						idx += size
						continue
					}
					reps := 1
					for pos := idx + size; pos <= len(tokens)-size; pos += size {
						if equalStringSlices(normalizedTokens(tokens[pos:pos+size]), unitNorm) {
							reps++
						} else {
							break
						}
					}
					if reps >= 5 {
						result = append(result, tokens[idx:idx+size*3]...)
						idx += size * reps
						changed = true
					} else {
						result = append(result, tokens[idx])
						idx++
					}
				}
				tokens = result
			}
		}
		out = append(out, strings.Join(tokens, " "))
	}
	return strings.Join(out, "\n")
}

func normalizedTokens(tokens []string) []string {
	out := make([]string, len(tokens))
	for i, tok := range tokens {
		out[i] = strings.Join(wordTokenRE.FindAllString(strings.ToLower(tok), -1), "")
	}
	return out
}

func hasNonEmptyToken(tokens []string) bool {
	for _, tok := range tokens {
		if tok != "" {
			return true
		}
	}
	return false
}

func equalStringSlices(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func splitScore(words []string, splitIdx, maxLineChars int) int {
	leftWords := words[:splitIdx]
	rightWords := words[splitIdx:]
	leftLen := len(leftWords) - 1
	for _, w := range leftWords {
		leftLen += visibleRuneCount(w)
	}
	rightLen := len(rightWords) - 1
	for _, w := range rightWords {
		rightLen += visibleRuneCount(w)
	}
	overflow := max(0, leftLen-maxLineChars) + max(0, rightLen-maxLineChars)
	diff := leftLen - rightLen
	if diff < 0 {
		diff = -diff
	}
	score := overflow*1000 + diff
	if leftLen > rightLen+6 {
		score += 2
	}
	prevPlain := stripSubtitleTags(leftWords[len(leftWords)-1])
	nextPlain := stripSubtitleTags(rightWords[0])
	if lastRune, size := utf8.DecodeLastRuneInString(prevPlain); size > 0 {
		switch lastRune {
		case '.', '?', '!', '…':
			score -= 18
		case ',', ';', ':', '—', '–':
			score -= 12
		}
	}
	prevWord := strings.TrimFunc(strings.ToLower(prevPlain), func(r rune) bool {
		return !unicode.IsLetter(r) && !unicode.IsDigit(r)
	})
	nextWord := strings.TrimFunc(strings.ToLower(nextPlain), func(r rune) bool {
		return !unicode.IsLetter(r) && !unicode.IsDigit(r)
	})
	if breakBeforeWords[nextWord] {
		score -= 6
	}
	if danglingEndWords[prevWord] {
		score += 14
	}
	if splitIdx == 1 && leftLen <= 4 {
		score += 12
	}
	if splitIdx == len(words)-1 && rightLen <= 4 {
		score += 12
	}
	return score
}

func splitWordsForWrap(text string) []string {
	raw := strings.Split(text, " ")
	if len(raw) >= 2 && (raw[0] == "-" || raw[0] == "–" || raw[0] == "—") {
		return append([]string{raw[0] + " " + raw[1]}, raw[2:]...)
	}
	return raw
}

func wrapSingleBlock(text string, maxLineChars int) string {
	if visibleRuneCount(text) <= maxLineChars {
		return text
	}
	words := splitWordsForWrap(text)
	if len(words) < 2 {
		return text
	}
	if visibleRuneCount(text) <= maxLineChars*2 {
		bestIdx := bestSplitIndex(words, maxLineChars)
		left := strings.Join(words[:bestIdx], " ")
		right := strings.Join(words[bestIdx:], " ")
		if visibleRuneCount(left) <= maxLineChars && visibleRuneCount(right) <= maxLineChars {
			return left + "\n" + right
		}
	}
	lines := []string{}
	current := []string{words[0]}
	currentLen := visibleRuneCount(words[0])
	for _, word := range words[1:] {
		wlen := visibleRuneCount(word)
		if currentLen+1+wlen <= maxLineChars {
			current = append(current, word)
			currentLen += 1 + wlen
		} else {
			lines = append(lines, strings.Join(current, " "))
			current = []string{word}
			currentLen = wlen
		}
	}
	lines = append(lines, strings.Join(current, " "))
	if len(lines) == 2 {
		bestIdx := bestSplitIndex(words, maxLineChars)
		left := strings.Join(words[:bestIdx], " ")
		right := strings.Join(words[bestIdx:], " ")
		if visibleRuneCount(left) <= maxLineChars && visibleRuneCount(right) <= maxLineChars {
			return left + "\n" + right
		}
	}
	return strings.Join(lines, "\n")
}

func bestSplitIndex(words []string, targetLineChars int) int {
	bestIdx := 1
	bestVal := splitScore(words, 1, targetLineChars)
	for k := 2; k < len(words); k++ {
		val := splitScore(words, k, targetLineChars)
		if val < bestVal {
			bestVal = val
			bestIdx = k
		}
	}
	return bestIdx
}

func WrapText(text string, maxLineChars int) string {
	if maxLineChars <= 0 {
		maxLineChars = MaxLineChars
	}
	if text == "" {
		return ""
	}
	wholeItalic := false
	inner := text
	if strings.HasPrefix(text, "<i>") && strings.HasSuffix(text, "</i>") {
		candidate := text[3 : len(text)-4]
		if !strings.Contains(candidate, "<i>") && !strings.Contains(candidate, "</i>") {
			wholeItalic = true
			inner = candidate
		}
	}
	rawLines := strings.Split(inner, "\n")
	lines := make([]string, 0, len(rawLines))
	for _, line := range rawLines {
		trimmed := strings.TrimSpace(line)
		if trimmed != "" {
			lines = append(lines, trimmed)
		}
	}
	if len(lines) == 0 {
		return ""
	}
	dialogueCount := 0
	for _, line := range lines {
		if dialogueLineRE.MatchString(line) {
			dialogueCount++
		}
	}
	var result string
	if len(lines) >= 2 && dialogueCount >= 2 {
		turnLimit := max(maxLineChars, DialogueMaxLineChars)
		wrapped := make([]string, len(lines))
		for i, line := range lines {
			wrapped[i] = wrapSingleBlock(line, turnLimit)
		}
		result = strings.Join(wrapped, "\n")
	} else if len(lines) <= 2 && allLinesWithin(lines, maxLineChars) {
		result = strings.Join(lines, "\n")
	} else {
		joined := strings.TrimSpace(multiSpaceRE.ReplaceAllString(strings.Join(lines, " "), " "))
		result = wrapSingleBlock(joined, maxLineChars)
	}
	if wholeItalic {
		return "<i>" + result + "</i>"
	}
	return result
}

func allLinesWithin(lines []string, limit int) bool {
	for _, line := range lines {
		if visibleRuneCount(line) > limit {
			return false
		}
	}
	return true
}

func maxReadDurationMS(vlen int) int {
	return max(2500, min(MaxCueDurationMS, vlen*160+2000))
}

func splitLongCue(cue Cue) []Cue {
	dur := cue.EndMS - cue.StartMS
	vlen := visibleRuneCount(cue.Text)
	if vlen <= MaxCueChars || (vlen <= 105 && dur <= MaxCueDurationMS) || dur < MinCueDurationMS*2 {
		return []Cue{cue}
	}
	wholeItalic := false
	inner := cue.Text
	if strings.HasPrefix(cue.Text, "<i>") && strings.HasSuffix(cue.Text, "</i>") {
		candidate := cue.Text[3 : len(cue.Text)-4]
		if !strings.Contains(candidate, "<i>") && !strings.Contains(candidate, "</i>") {
			wholeItalic = true
			inner = candidate
		}
	}
	rawLines := strings.Split(inner, "\n")
	lines := make([]string, 0, len(rawLines))
	dialogueCount := 0
	for _, line := range rawLines {
		trimmed := strings.TrimSpace(line)
		if trimmed != "" {
			lines = append(lines, trimmed)
			if dialogueLineRE.MatchString(trimmed) {
				dialogueCount++
			}
		}
	}
	if len(lines) >= 2 && dialogueCount >= 2 {
		return []Cue{cue}
	}
	joined := strings.TrimSpace(multiSpaceRE.ReplaceAllString(strings.Join(lines, " "), " "))
	words := strings.Split(joined, " ")
	if len(words) < 4 {
		return []Cue{cue}
	}
	targetHalf := max(MaxLineChars, visibleRuneCount(joined)/2)
	bestIdx := bestSplitIndex(words, targetHalf)
	leftText := strings.Join(words[:bestIdx], " ")
	rightText := strings.Join(words[bestIdx:], " ")
	leftLen := max(1, visibleRuneCount(leftText))
	rightLen := max(1, visibleRuneCount(rightText))
	ratio := float64(leftLen) / float64(leftLen+rightLen)
	mid := cue.StartMS + max(MinCueDurationMS, min(dur-MinCueDurationMS, int(math.Round(float64(dur)*ratio))))
	minGap := MinCueGapMS
	leftNorm := normalizeCompareText(leftText)
	if leftNorm != "" && leftNorm == normalizeCompareText(rightText) {
		minGap = max(MinCueGapMS, DuplicateMergeGapMS+10, MaxLoopGapMS+10)
	}
	gap := 0
	if mid-cue.StartMS > minGap+200 {
		gap = minGap
	}
	leftEnd := mid - gap
	if leftEnd <= cue.StartMS || cue.EndMS <= mid {
		return []Cue{cue}
	}
	if wholeItalic {
		leftText = "<i>" + leftText + "</i>"
		rightText = "<i>" + rightText + "</i>"
	} else if strings.Contains(inner, "<i>") || strings.Contains(inner, "</i>") {
		if strings.Count(leftText, "<i>") > strings.Count(leftText, "</i>") {
			leftText += "</i>"
			rightText = "<i>" + rightText
		}
		leftText = balanceItalicTags(leftText)
		rightText = balanceItalicTags(rightText)
	}
	leftCues := splitLongCue(Cue{StartMS: cue.StartMS, EndMS: leftEnd, Text: leftText})
	rightCues := splitLongCue(Cue{StartMS: mid, EndMS: cue.EndMS, Text: rightText})
	return append(leftCues, rightCues...)
}

func collapseRepetitionLoops(cues []Cue) []Cue {
	if len(cues) == 0 {
		return nil
	}
	merged := make([]Cue, 0, len(cues))
	idx := 0
	for idx < len(cues) {
		norm := normalizeCompareText(cues[idx].Text)
		runEnd := idx + 1
		for runEnd < len(cues) && norm != "" && normalizeCompareText(cues[runEnd].Text) == norm && cues[runEnd].StartMS-cues[runEnd-1].EndMS <= MaxLoopGapMS {
			runEnd++
		}
		run := cues[idx:runEnd]
		if len(run) == 1 || norm == "" {
			merged = append(merged, cues[idx])
			idx = runEnd
			continue
		}
		if len(run) >= 4 {
			merged = append(merged, run[0])
			idx = runEnd
			continue
		}
		cur := run[0]
		for _, nxt := range run[1:] {
			if nxt.StartMS-cur.EndMS <= DuplicateMergeGapMS {
				cur.EndMS = min(max(cur.EndMS, nxt.EndMS), cur.StartMS+MaxCueDurationMS)
			} else {
				merged = append(merged, cur)
				cur = nxt
			}
		}
		merged = append(merged, cur)
		idx = runEnd
	}
	return merged
}

func combineSimultaneousText(firstText, secondText string) string {
	withDash := func(line string) string {
		trimmed := strings.TrimSpace(line)
		if dialogueLineRE.MatchString(trimmed) {
			return trimmed
		}
		return "- " + trimmed
	}
	firstLine := strings.Split(firstText, "\n")[0]
	secondLine := strings.Split(secondText, "\n")[0]
	return withDash(firstLine) + "\n" + withDash(secondLine)
}

func resolveOverlaps(cues []Cue, durationMS int) []Cue {
	resolved := make([]Cue, 0, len(cues))
	idx := 0
	for idx < len(cues) {
		clusterStart := cues[idx].StartMS
		clusterEnd := cues[idx].EndMS
		endIdx := idx + 1
		for endIdx < len(cues) && cues[endIdx].StartMS < clusterEnd && cues[endIdx].StartMS-clusterStart < SimultaneousOverlapMS {
			clusterEnd = max(clusterEnd, cues[endIdx].EndMS)
			endIdx++
		}
		cluster := cues[idx:endIdx]
		idx = endIdx

		deduped := make([]Cue, 0, len(cluster))
		for _, c := range cluster {
			norm := normalizeCompareText(c.Text)
			if len(deduped) > 0 && norm != "" && norm == normalizeCompareText(deduped[len(deduped)-1].Text) {
				prev := &deduped[len(deduped)-1]
				capEnd := prev.StartMS + MaxCueDurationMS
				if durationMS > 0 {
					capEnd = min(capEnd, durationMS)
				}
				prev.EndMS = min(max(prev.EndMS, c.EndMS), capEnd)
			} else {
				deduped = append(deduped, c)
			}
		}

		var emitted []Cue
		if len(deduped) == 2 && !strings.Contains(deduped[0].Text, "\n") && !strings.Contains(deduped[1].Text, "\n") {
			capEnd := deduped[0].StartMS + MaxCueDurationMS
			if durationMS > 0 {
				capEnd = min(capEnd, durationMS)
			}
			mergedEnd := min(max(deduped[0].EndMS, deduped[1].EndMS), capEnd)
			emitted = []Cue{{StartMS: deduped[0].StartMS, EndMS: mergedEnd, Text: combineSimultaneousText(deduped[0].Text, deduped[1].Text)}}
		} else if len(deduped) == 1 {
			emitted = deduped
		} else {
			spanStart := deduped[0].StartMS
			spanEnd := deduped[0].EndMS
			for _, c := range deduped[1:] {
				spanEnd = max(spanEnd, c.EndMS)
			}
			if durationMS > 0 {
				spanEnd = min(spanEnd, durationMS)
			}
			if endIdx < len(cues) && cues[endIdx].StartMS < spanEnd {
				limit := cues[endIdx].StartMS - MinCueGapMS
				if limit >= spanStart+len(deduped) {
					spanEnd = limit
				} else {
					spanEnd = cues[endIdx].StartMS
				}
			}
			n := len(deduped)
			total := spanEnd - spanStart
			if total >= n {
				slot := float64(total) / float64(n)
				for k, c := range deduped {
					s := spanStart + int(math.Round(float64(k)*slot))
					e := spanEnd
					if k < n-1 {
						e = spanStart + int(math.Round(float64(k+1)*slot))
						if e-s > MinCueGapMS+200 {
							e -= MinCueGapMS
						}
					}
					if e > s {
						emitted = append(emitted, Cue{StartMS: s, EndMS: min(e, s+MaxCueDurationMS), Text: c.Text})
					}
				}
			} else if total > 0 {
				for k := range total - 1 {
					emitted = append(emitted, Cue{StartMS: spanStart + k, EndMS: spanStart + k + 1, Text: deduped[k].Text})
				}
				tailParts := make([]string, 0, n-(total-1))
				for _, c := range deduped[total-1:] {
					tailParts = append(tailParts, c.Text)
				}
				emitted = append(emitted, Cue{StartMS: spanStart + total - 1, EndMS: spanStart + total, Text: strings.Join(tailParts, "\n")})
			}
		}

		for _, item := range emitted {
			if len(resolved) > 0 {
				prev := &resolved[len(resolved)-1]
				if item.StartMS < prev.EndMS {
					if item.StartMS-MinCueGapMS > prev.StartMS {
						prev.EndMS = item.StartMS - MinCueGapMS
					} else if item.StartMS > prev.StartMS {
						prev.EndMS = item.StartMS
					} else {
						item.StartMS = prev.EndMS
					}
				}
			}
			if item.EndMS > item.StartMS {
				resolved = append(resolved, item)
			}
		}
	}
	return resolved
}

func extendShortCues(cues []Cue, durationMS int) {
	for i := range cues {
		vlen := visibleRuneCount(cues[i].Text)
		desired := max(MinCueDurationMS, min(MaxCueDurationMS, int(math.Ceil(float64(vlen)*1000.0/TargetCPS))))
		desired = min(desired, maxReadDurationMS(vlen))
		ceiling := cues[i].StartMS + MaxCueDurationMS
		if durationMS > 0 {
			ceiling = durationMS
		}
		if i+1 < len(cues) {
			gapNeeded := MinCueGapMS
			curNorm := normalizeCompareText(cues[i].Text)
			if curNorm != "" && curNorm == normalizeCompareText(cues[i+1].Text) {
				gapNeeded = max(MinCueGapMS, DuplicateMergeGapMS+10, MaxLoopGapMS+10)
			}
			ceiling = min(ceiling, cues[i+1].StartMS-gapNeeded)
		}
		targetEnd := min(cues[i].StartMS+desired, ceiling)
		if targetEnd > cues[i].EndMS {
			cues[i].EndMS = targetEnd
		}
	}
}

func stabilizeTranscriptionText(text string) string {
	current := collapseInternalStutter(text)
	for range 4 {
		wrapped := WrapText(current, MaxLineChars)
		collapsed := collapseInternalStutter(wrapped)
		if collapsed == wrapped {
			return collapsed
		}
		current = collapsed
	}
	return WrapText(current, MaxLineChars)
}

func NormalizeCues(cues []Cue, durationMS int) []Cue {
	cleaned := make([]Cue, 0, len(cues))
	for _, cue := range cues {
		start := max(0, cue.StartMS)
		end := cue.EndMS
		if durationMS > 0 {
			end = min(end, durationMS)
		}
		if end <= start {
			continue
		}
		text := stabilizeTranscriptionText(CleanCueText(cue.Text))
		if text == "" || isSpamCueText(text, true) {
			continue
		}
		cleaned = append(cleaned, Cue{StartMS: start, EndMS: end, Text: text})
	}
	sort.SliceStable(cleaned, func(i, j int) bool {
		if cleaned[i].StartMS != cleaned[j].StartMS {
			return cleaned[i].StartMS < cleaned[j].StartMS
		}
		return cleaned[i].EndMS < cleaned[j].EndMS
	})
	deduped := collapseRepetitionLoops(cleaned)

	capped := make([]Cue, 0, len(deduped))
	for _, cue := range deduped {
		capEnd := min(cue.StartMS+MaxCueDurationMS, cue.StartMS+maxReadDurationMS(visibleRuneCount(cue.Text)))
		if durationMS > 0 {
			capEnd = min(capEnd, durationMS)
		}
		cue.EndMS = min(cue.EndMS, capEnd)
		if cue.EndMS > cue.StartMS {
			capped = append(capped, cue)
		}
	}

	nonOverlapping := resolveOverlaps(capped, durationMS)
	nonOverlapping = collapseRepetitionLoops(nonOverlapping)
	extendShortCues(nonOverlapping, durationMS)

	current := nonOverlapping
	for range 4 {
		expanded := make([]Cue, 0, len(current))
		didSplit := false
		for _, cue := range current {
			pieces := splitLongCue(cue)
			if len(pieces) > 1 {
				didSplit = true
			}
			for _, piece := range pieces {
				piece.Text = stabilizeTranscriptionText(piece.Text)
				capEnd := min(piece.StartMS+MaxCueDurationMS, piece.StartMS+maxReadDurationMS(visibleRuneCount(piece.Text)))
				if durationMS > 0 {
					capEnd = min(capEnd, durationMS)
				}
				piece.EndMS = min(piece.EndMS, capEnd)
				if piece.EndMS > piece.StartMS {
					expanded = append(expanded, piece)
				}
			}
		}
		if didSplit {
			expanded = collapseRepetitionLoops(expanded)
		}
		extendShortCues(expanded, durationMS)
		if !didSplit && len(expanded) == len(current) {
			current = expanded
			break
		}
		current = expanded
	}

	for i := range current {
		current[i].Index = i + 1
		current[i].Text = WrapText(current[i].Text, MaxLineChars)
	}
	return current
}

func PolishTranslatedCues(cues []Cue) []Cue {
	out := make([]Cue, len(cues))
	for i, cue := range cues {
		cleaned := CleanCueText(cue.Text)
		if cleaned != "" {
			cue.Text = WrapText(cleaned, MaxLineChars)
		} else {
			cue.Text = strings.TrimSpace(cue.Text)
		}
		out[i] = cue
	}
	return out
}

func ValidateInvariants(cues []Cue, durationMS int) error {
	prevStart := -1
	prevEnd := -1
	for i, cue := range cues {
		if cue.StartMS < 0 || cue.EndMS <= cue.StartMS {
			return fmt.Errorf("cue %d has invalid timing bounds: %d..%d", i+1, cue.StartMS, cue.EndMS)
		}
		if durationMS > 0 && cue.EndMS > durationMS {
			return fmt.Errorf("cue %d exceeds duration %d: end=%d", i+1, durationMS, cue.EndMS)
		}
		if cue.StartMS < prevStart {
			return fmt.Errorf("cue %d is out of order: %d < %d", i+1, cue.StartMS, prevStart)
		}
		if cue.StartMS < prevEnd {
			return fmt.Errorf("cue %d overlaps previous cue: %d < %d", i+1, cue.StartMS, prevEnd)
		}
		if cue.EndMS-cue.StartMS > MaxCueDurationMS {
			return fmt.Errorf("cue %d exceeds max duration: %dms", i+1, cue.EndMS-cue.StartMS)
		}
		if strings.TrimSpace(stripSubtitleTags(cue.Text)) == "" {
			return fmt.Errorf("cue %d has empty visible text", i+1)
		}
		if strings.Contains(cue.Text, "\t") {
			return fmt.Errorf("cue %d contains raw tab character", i+1)
		}
		prevStart = cue.StartMS
		prevEnd = cue.EndMS
	}
	return nil
}
