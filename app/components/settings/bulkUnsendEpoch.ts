let epoch = 0;

export function bulkUnsendEpoch(): number {
  return epoch;
}

export function stopBulkUnsends(): void {
  epoch += 1;
}
