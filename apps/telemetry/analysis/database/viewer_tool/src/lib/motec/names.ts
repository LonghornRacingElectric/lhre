// File-name helpers for MoTeC and live exports.
//
// The trim is a loop and not /^_+|_+$/. That regex takes quadratic time on a
// long run of "_" in the middle of a name (CodeQL js/polynomial-redos), and
// the names come from request fields.

const SAFE_NAME_RE = /[^A-Za-z0-9_.-]+/g;

export function trimUnderscores(value: string): string {
  let start = 0;
  let end = value.length;
  while (start < end && value[start] === "_") start += 1;
  while (end > start && value[end - 1] === "_") end -= 1;
  return value.slice(start, end);
}

// Segment export names: each run of unsafe characters becomes one "_".
export function safeExportName(value: string): string {
  return trimUnderscores(value.replace(SAFE_NAME_RE, "_")) || "export";
}

// Live export names: each unsafe character becomes its own "_".
export function safeLiveName(value: string): string {
  return trimUnderscores([...value].map((c) => (/[a-z0-9._-]/i.test(c) ? c : "_")).join("")) || "live";
}
