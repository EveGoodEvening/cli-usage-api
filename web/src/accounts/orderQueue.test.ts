import { describe, expect, it } from "vitest";
import { OrderQueue } from "./orderQueue";

describe("optimistic account order", () => {
  it("serializes writes and sends only the latest intervening keyboard move", () => {
    const queue = new OrderQueue();
    expect(queue.stage(["b", "a", "c"])).toBe(true);
    expect(queue.stage(["a", "b", "c"])).toBe(false);
    expect(queue.stage(["a", "c", "b"])).toBe(false);
    expect(queue.displayed).toEqual(["a", "c", "b"]);
    expect(queue.accepted(["b", "a", "c"])).toEqual(["a", "c", "b"]);
    expect(queue.accepted(["a", "c", "b"])).toBeNull();
    expect(queue.displayed).toBeNull();
  });

  it("never resends an order already acknowledged, including after a deletion", () => {
    const queue = new OrderQueue();
    queue.stage(["a", "c", "b"]);
    queue.stage(["c", "a", "b"]);
    expect(queue.rebase(["a", "b"])).toBe(true);
    expect(queue.displayed).toEqual(["a", "b"]);
    expect(queue.accepted(["a", "b"])).toBeNull();
  });

  it("drops a pending permutation after a concurrent addition or a failed write", () => {
    const queue = new OrderQueue();
    queue.stage(["b", "a"]);
    queue.stage(["a", "b"]);
    expect(queue.rebase(["a", "b", "c"])).toBe(false);
    expect(queue.accepted(["b", "a"])).toBeNull();
    expect(queue.stage(["a", "b", "c"])).toBe(true);
    queue.stage(["c", "a", "b"]);
    queue.reset();
    expect(queue.displayed).toBeNull();
    expect(queue.stage(["b", "a", "c"])).toBe(true);
    expect(queue.accepted(["b", "a", "c"])).toBeNull();
  });
});
