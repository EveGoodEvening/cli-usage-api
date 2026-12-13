// While a PUT is in flight, show the newest order and retain just one successor.
// Acknowledgement rebases that successor on the exact ids returned by the server.
import { reconcilePending, sameOrder } from "../reorder";

export class OrderQueue {
  private latest: string[] | null = null;
  private pending: string[] | null = null;

  get displayed(): string[] | null {
    return this.latest;
  }

  /** True when the caller must start a writer. Subsequent moves only replace the queue. */
  stage(ids: string[]): boolean {
    const start = this.latest === null;
    this.latest = ids;
    if (!start) this.pending = ids;
    return start;
  }

  /** An independent list reload may remove ids or introduce an unknown account. */
  rebase(server: string[]): boolean {
    if (this.latest === null) return true;
    const visible = reconcilePending(this.latest, server);
    this.pending = reconcilePending(this.pending, server);
    if (!visible) {
      // The PUT still owns the writer slot until its reply, but cannot send a stale order next.
      this.pending = null;
      return false;
    }
    this.latest = visible;
    return true;
  }

  /** Return the next PUT, if any, or release the writer slot. */
  accepted(server: string[]): string[] | null {
    const follow = reconcilePending(this.pending, server);
    this.pending = null;
    this.latest = follow && !sameOrder(follow, server) ? follow : null;
    return this.latest;
  }

  reset(): void {
    this.latest = null;
    this.pending = null;
  }
}
