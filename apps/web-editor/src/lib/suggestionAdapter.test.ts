import assert from "node:assert/strict";
import test from "node:test";
import { normalizeAnalyzeResponse } from "./analysis";
import { mergeLlmJobIntoAnalysis } from "./llmStatus";
import { getPrimaryReplacement, normalizeGatewaySuggestions } from "./suggestionAdapter";
import { resolveSuggestionMatch } from "./textSurface";
import type { AnalyzeResponse } from "@shared/schemas/contracts";

const text = "আমি বাংলা লিখি  ।। বাংলা বাংলা ভাষা খুব সুন্দর !!";
const local = {
  id: "local-1", rule_id: "local.spacing", category: "spacing", subtype: "spacing", span_start: 3, span_end: 4,
  original_text: " ", replacement_options: [""], confidence: 1, explanation_bn: "স্থানীয়", explanation_en: "local", source: "rule", severity: "low",
} as const;
const camel = {
  id: "g1", ruleId: "ai.grammar", type: "grammar", severity: "medium", originalText: "বাংলা", suggestedText: "বাংলা ভাষা",
  replacementOptions: ["বাংলা ভাষা"], explanationBn: "পরামর্শ", span: { startIndex: 4, endIndex: 9 }, confidence: 0.9, source: "model", provider: "gemini",
};
function current(): AnalyzeResponse { return normalizeAnalyzeResponse({ text, suggestions: [local] as any, llm_status: "queued", llm_used: false }, text, "standard"); }

test("camelCase completed async job normalizes replacement_options", () => {
  const merged = normalizeAnalyzeResponse(mergeLlmJobIntoAnalysis(current(), { status: "completed", llm_status: "completed", llm_requested: true, llm_attempted: true, llm_used: true, llm_provider: "gemini", suggestions: [camel] } as any), text, "standard");
  assert.deepEqual(merged.suggestions[0]?.replacement_options, ["বাংলা ভাষা"]);
  assert.doesNotThrow(() => getPrimaryReplacement(merged.suggestions[0]));
});

test("completed_empty job can carry local camelCase suggestions", () => {
  const merged = normalizeAnalyzeResponse(mergeLlmJobIntoAnalysis(current(), { status: "completed_empty", llm_status: "completed_empty", llm_used: true, suggestions: [camel] } as any), text, "standard");
  assert.equal(merged.llm_status, "completed_empty");
  assert.deepEqual(merged.suggestions[0]?.replacement_options, ["বাংলা ভাষা"]);
});

test("provider failure preserves local suggestions when job suggestions are empty or invalid", () => {
  const merged = normalizeAnalyzeResponse(mergeLlmJobIntoAnalysis(current(), { status: "failed", llm_status: "failed", llm_used: false, suggestions: [null] } as any), text, "standard");
  assert.equal(merged.suggestions[0]?.id, "local-1");
});

test("missing replacementOptions falls back safely and suggestedText is used", () => {
  assert.deepEqual(normalizeGatewaySuggestions([{ ...camel, replacementOptions: undefined }])[0]?.replacement_options, ["বাংলা ভাষা"]);
  assert.deepEqual(normalizeGatewaySuggestions([{ ...camel, replacementOptions: undefined, suggestedText: undefined }])[0]?.replacement_options, []);
});

test("invalid/null entries and invalid spans are dropped", () => {
  assert.equal(normalizeGatewaySuggestions([null, { ...camel, span: { startIndex: 9, endIndex: 4 } }, camel]).length, 1);
});

test("mixed camelCase and snake_case arrays normalize", () => {
  const snake = { id: "s1", rule_id: "x", category: "clarity", span_start: 1, span_end: 2, original_text: "আ", replacement_options: ["ই"], explanation_bn: "", explanation_en: "", source: "model" };
  const out = normalizeGatewaySuggestions([camel, snake]);
  assert.deepEqual(out.map((s) => s.replacement_options[0]), ["বাংলা ভাষা", "ই"]);
});

test("terminal result replaces stale queued llm_used=false", () => {
  const merged = normalizeAnalyzeResponse(mergeLlmJobIntoAnalysis(current(), { status: "completed", llm_status: "completed", llm_used: true, suggestions: [camel] } as any), text, "standard");
  assert.equal(merged.llm_used, true);
});

test("resolves repeated mixed-language correction after an emoji with UTF-16 offsets", () => {
  const sourceText = "🙂 এই draft review করুন। এই draft review করুন।";
  const originalText = "এই draft review করুন";
  const utf16Start = sourceText.lastIndexOf(originalText);
  const codePointStart = Array.from(sourceText.slice(0, utf16Start)).length;
  const codePointEnd = codePointStart + Array.from(originalText).length;
  const suggestion = normalizeGatewaySuggestions([{
    id: "unicode-span-1",
    ruleId: "writing.mixed",
    type: "grammar",
    severity: "medium",
    originalText,
    suggestedText: "এই draft যাচাই করুন",
    replacementOptions: ["এই draft যাচাই করুন"],
    span: {
      startIndex: codePointStart,
      endIndex: codePointEnd,
      codePointStartIndex: codePointStart,
      codePointEndIndex: codePointEnd,
      utf16StartIndex: utf16Start,
      utf16EndIndex: utf16Start + originalText.length,
    },
    confidence: 0.9,
    source: "model",
  }], sourceText)[0];

  assert.ok(suggestion);
  const match = resolveSuggestionMatch(sourceText, suggestion);
  assert.equal(match.status, "current");
  if (match.status === "current") {
    assert.equal(match.spanStart, utf16Start);
    assert.equal(match.spanEnd, utf16Start + originalText.length);
    const corrected = sourceText.slice(0, match.spanStart)
      + getPrimaryReplacement(suggestion)
      + sourceText.slice(match.spanEnd);
    assert.equal(corrected, "🙂 এই draft review করুন। এই draft যাচাই করুন।");
  }
});

test("uses a complete UTF-16 pair without mixing coordinate systems", () => {
  const complete = { ...camel, span: { startIndex: 4, endIndex: 9, codePointStartIndex: 4, codePointEndIndex: 9, utf16StartIndex: 5, utf16EndIndex: 10 } };
  const partial = { ...complete, span: { ...complete.span, utf16EndIndex: undefined } };
  const normalized = normalizeGatewaySuggestions([complete, partial]);
  assert.deepEqual(normalized.map(({ span_start, span_end }) => [span_start, span_end]), [[5, 10], [4, 9]]);
  assert.deepEqual(normalizeGatewaySuggestions(normalized).map(({ span_start, span_end }) => [span_start, span_end]), [[5, 10], [4, 9]]);
});

test("rejects reversed explicit UTF-16 spans rather than selecting a different coordinate pair", () => {
  assert.equal(normalizeGatewaySuggestions([{ ...camel, span: { startIndex: 4, endIndex: 9, utf16StartIndex: 10, utf16EndIndex: 5 } }]).length, 0);
});
