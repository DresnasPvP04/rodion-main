const GROUP = /\[\s*(S\d+(?:\s*[,;]\s*S?\d+)*)\s*\](?!\()/g
const UNFINISHED = /\[\s*(?:S[\d,;\sS]*)?$/

/** "[S1, S2]" → "[S1](#source-S1)[S2](#source-S2)". A marker still being streamed is hidden. */
export function linkMarkers(text: string, prefix: string): string {
  return text
    .replace(UNFINISHED, '')
    .replace(GROUP, (_, group: string) =>
      [...group.matchAll(/\d+/g)].map(([n]) => `[S${n}](${prefix}S${n})`).join(''),
    )
}
