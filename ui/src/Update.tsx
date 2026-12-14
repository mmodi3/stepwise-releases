import type { Update } from "./types";

export function Download({ update }: { update: Update }) {
  const link = update.download || update.page;
  return link ? (
    <a className="button go" href={link} target="_blank" rel="noreferrer">
      Download
    </a>
  ) : null;
}

/** When it was last looked for, in the person's own time. */
export function whenChecked(checked: Update["checked"]): string {
  if (checked === null || checked === "") return "";
  const date = new Date(typeof checked === "number" ? checked * 1000 : checked);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleString();
}
