// Number patterns for {{formatNumber value "PATTERN"}}, e.g. "# ##0.00", "#,##0.00", "#.##0,00", "# ##0".
// Must stay in sync with NumberPattern.cs in the Windows Print Service.

type ParsedNumberPattern = {
  prefix: string;
  suffix: string;
  minIntegerDigits: number;
  groupSeparator: string;
  groupSize: number;
  decimalSeparator: string;
  minFractionDigits: number;
  maxFractionDigits: number;
};

const isPlaceholder = (ch: string) => ch === "0" || ch === "#";
const countOf = (text: string, predicate: (ch: string) => boolean) =>
  Array.from(text).filter(predicate).length;

export function parseNumberPattern(pattern: string): ParsedNumberPattern | null {
  if (!pattern) return null;

  let first = -1;
  let last = -1;
  for (let i = 0; i < pattern.length; i++) {
    if (!isPlaceholder(pattern[i])) continue;
    if (first < 0) first = i;
    last = i;
  }
  if (first < 0) return null;

  const core = pattern.slice(first, last + 1);
  const separators: number[] = [];
  for (let i = 0; i < core.length; i++) {
    if (!isPlaceholder(core[i])) separators.push(i);
  }

  let decimalIndex = -1;
  if (separators.length > 0) {
    const distinct = new Set(separators.map((i) => core[i])).size;
    const lastSep = separators[separators.length - 1];
    if (distinct > 1) {
      decimalIndex = lastSep;
    } else if (core[lastSep] !== " " && separators.length === 1) {
      const trailing = core.length - lastSep - 1;
      const isGroup = trailing === 3 && core[0] === "#";
      if (!isGroup) decimalIndex = lastSep;
    }
  }

  const integerPart = decimalIndex < 0 ? core : core.slice(0, decimalIndex);
  const fractionPart = decimalIndex < 0 ? "" : core.slice(decimalIndex + 1);

  let groupSeparator = "";
  let groupSize = 0;
  let lastGroup = -1;
  for (let i = 0; i < integerPart.length; i++) {
    if (!isPlaceholder(integerPart[i])) lastGroup = i;
  }
  if (lastGroup >= 0) {
    groupSeparator = integerPart[lastGroup];
    groupSize = countOf(integerPart.slice(lastGroup + 1), isPlaceholder);
  }

  return {
    prefix: pattern.slice(0, first),
    suffix: pattern.slice(last + 1),
    minIntegerDigits: countOf(integerPart, (ch) => ch === "0"),
    groupSeparator,
    groupSize,
    decimalSeparator: decimalIndex < 0 ? "" : core[decimalIndex],
    minFractionDigits: countOf(fractionPart, (ch) => ch === "0"),
    maxFractionDigits: countOf(fractionPart, isPlaceholder),
  };
}

export function formatWithNumberPattern(amount: number, parsed: ParsedNumberPattern): string {
  const factor = 10 ** parsed.maxFractionDigits;
  const scaled = Math.floor(Math.abs(amount) * factor + 0.5);
  const digits = scaled.toFixed(0).padStart(parsed.maxFractionDigits + 1, "0");

  let intDigits = digits.slice(0, digits.length - parsed.maxFractionDigits);
  let fracDigits = digits.slice(digits.length - parsed.maxFractionDigits);

  let fracLength = fracDigits.length;
  while (fracLength > parsed.minFractionDigits && fracDigits[fracLength - 1] === "0") fracLength--;
  fracDigits = fracDigits.slice(0, fracLength);

  intDigits = intDigits.replace(/^0+/, "").padStart(parsed.minIntegerDigits, "0");

  let grouped = "";
  for (let i = 0; i < intDigits.length; i++) {
    if (i > 0 && parsed.groupSize > 0 && (intDigits.length - i) % parsed.groupSize === 0) {
      grouped += parsed.groupSeparator;
    }
    grouped += intDigits[i];
  }

  const sign = amount < 0 && scaled > 0 ? "-" : "";
  const fraction = fracDigits ? parsed.decimalSeparator + fracDigits : "";
  return `${parsed.prefix}${sign}${grouped}${fraction}${parsed.suffix}`;
}
