/** Offsets are UTF-16, matching both JavaScript strings and Monaco positions. */
export interface TextChange {
    start: number;
    end: number;
    text: string;
}

function changedSpan(before: string, after: string, offset: number): TextChange | null {
    if (before === after) return null;
    let start = 0;
    const limit = Math.min(before.length, after.length);
    while (start < limit && before[start] === after[start]) start++;
    // Do not place an edit boundary between the halves of a Unicode character.
    if (start > 0 && /[\uD800-\uDBFF]/.test(before[start - 1])) start--;
    let suffix = 0;
    while (suffix < before.length - start && suffix < after.length - start && before[before.length - suffix - 1] === after[after.length - suffix - 1]) suffix++;
    if (suffix > 0 && /[\uDC00-\uDFFF]/.test(before[before.length - suffix])) suffix--;
    return {start: offset + start, end: offset + before.length - suffix, text: after.slice(start, after.length - suffix)};
}

/** Reference rewrites retain line structure, so unchanged lines stay untouched. */
export function textChanges(before: string, after: string): TextChange[] {
    if (before === after) return [];
    const oldLines = before.split('\n');
    const newLines = after.split('\n');
    if (oldLines.length !== newLines.length) {
        const change = changedSpan(before, after, 0);
        return change ? [change] : [];
    }
    const changes: TextChange[] = [];
    let offset = 0;
    for (let index = 0; index < oldLines.length; index++) {
        const change = changedSpan(oldLines[index], newLines[index], offset);
        if (change) changes.push(change);
        offset += oldLines[index].length + 1;
    }
    return changes;
}

/** Keep positions anchored to surrounding text rather than old line columns. */
export function mapTextOffset(offset: number, changes: TextChange[]): number {
    let delta = 0;
    for (const change of changes) {
        if (offset < change.start) break;
        if (offset < change.end) return change.start + delta + Math.min(offset - change.start, change.text.length);
        delta += change.text.length - (change.end - change.start);
    }
    return offset + delta;
}
