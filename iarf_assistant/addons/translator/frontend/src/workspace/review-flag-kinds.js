export const REVIEW_FLAG_KINDS = [
  ["assumption", "Assumption", "A reading or decision the text does not settle."],
  ["source_defect", "Source problem", "A misprint, gap or error in the source."],
  ["unverified", "Unverified", "A name, date, quotation or fact not yet checked."],
  ["departure", "Departure", "A deliberate change from the source's form or content."],
  ["revisit", "Revisit", "Something to come back to once more of the text is done."]
];

export const REVIEW_FLAG_KIND_LABELS = Object.fromEntries(
  REVIEW_FLAG_KINDS.map(([kind, label]) => [kind, label])
);
