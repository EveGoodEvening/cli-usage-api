// Pointer geometry and keyboard focus are independent of persistence and server data.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { dropIndex, isMoveKey, keyMove, move, sameOrder } from "../reorder";

/** Edge autoscroll zone and step while dragging. */
const EDGE = 48;
const EDGE_STEP = 12;

interface Drag {
  id: string;
  from: number;
  ids: string[];
  pointerId: number;
  startY: number;
  scrollY0: number;
  /** Midpoints of the other rows, in client coordinates at drag start. */
  midpoints: number[];
  /** Insertion-line offsets within the list, one per possible target index. */
  lines: number[];
  lastY: number;
  target: number;
}

/** The dragged row follows the pointer, including any scroll since the drag began. */
function dragOffset(drag: Drag): number {
  return drag.lastY + (window.scrollY - drag.scrollY0) - drag.startY;
}

interface DragOptions {
  shown: string[];
  rowBusy: boolean;
  writable: boolean;
  commitOrder: (next: string[], movedId: string) => void;
  onCancelled: () => void;
}

export function useAccountDrag({ shown, rowBusy, writable, commitOrder, onCancelled }: DragOptions) {
  const [drag, setDrag] = useState<Drag | null>(null);
  const [focusId, setFocusId] = useState<string | null>(null);

  const listRef = useRef<HTMLUListElement>(null);
  const rows = useRef(new Map<string, HTMLLIElement>());
  const grips = useRef(new Map<string, HTMLButtonElement>());
  const dragRef = useRef<Drag | null>(null);
  const frame = useRef<number | null>(null);

  const cancelDrag = useCallback(() => {
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
    dragRef.current = null;
    setDrag(null);
  }, []);

  // Geometry is based on the rows measured at pointer-down. Never apply an old
  // index to a freshly reloaded list or a newly read-only panel.
  useLayoutEffect(() => {
    const current = dragRef.current;
    if (current && (!writable || rowBusy || !sameOrder(current.ids, shown))) cancelDrag();
  }, [cancelDrag, rowBusy, shown, writable]);

  // Keyboard moves keep focus on the moved row's grip.
  useLayoutEffect(() => {
    if (focusId === null) return;
    grips.current.get(focusId)?.focus();
    setFocusId(null);
  }, [focusId]);

  const keyboardMove = (id: string, key: string) => {
    if (!writable || !isMoveKey(key) || rowBusy || dragRef.current) return false;
    const next = keyMove(shown, id, key);
    if (next) {
      commitOrder(next, id);
      setFocusId(id);
    }
    return true;
  };

  // Pointer drag

  const dragAt = (current: Drag, clientY: number) => {
    const y = clientY + (window.scrollY - current.scrollY0);
    const target = dropIndex(current.midpoints, y);
    const next = { ...current, lastY: clientY, target };
    dragRef.current = next;
    setDrag(next);
  };

  const edgeScroll = () => {
    frame.current = null;
    const current = dragRef.current;
    if (!current) return;
    const step =
      current.lastY < EDGE ? -EDGE_STEP : current.lastY > window.innerHeight - EDGE ? EDGE_STEP : 0;
    if (step === 0) return;
    window.scrollBy(0, step);
    dragAt(current, current.lastY);
    frame.current = requestAnimationFrame(edgeScroll);
  };

  const onGripDown = (event: ReactPointerEvent<HTMLButtonElement>, id: string) => {
    if (!event.isPrimary || event.button !== 0 || rowBusy || !writable) return;
    const listEl = listRef.current;
    if (!listEl) return;
    event.preventDefault();
    event.currentTarget.focus();
    event.currentTarget.setPointerCapture(event.pointerId);
    const listTop = listEl.getBoundingClientRect().top;
    const rects = shown.map((rowId) => rows.current.get(rowId)?.getBoundingClientRect() ?? null);
    const from = shown.indexOf(id);
    const others = rects.filter((_, i) => i !== from);
    const midpoints = others.map((r) => (r ? r.top + r.height / 2 : 0));
    const lines = [
      (others[0]?.top ?? 0) - listTop,
      ...others.map((r) => (r ? r.bottom - listTop : 0)),
    ];
    const next: Drag = {
      id,
      from,
      ids: shown,
      pointerId: event.pointerId,
      startY: event.clientY,
      scrollY0: window.scrollY,
      midpoints,
      lines,
      lastY: event.clientY,
      target: from,
    };
    dragRef.current = next;
    setDrag(next);
  };

  const onGripMove = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const current = dragRef.current;
    if (!current || current.pointerId !== event.pointerId) return;
    dragAt(current, event.clientY);
    const nearEdge = event.clientY < EDGE || event.clientY > window.innerHeight - EDGE;
    if (nearEdge && frame.current === null) frame.current = requestAnimationFrame(edgeScroll);
  };

  const onGripUp = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const current = dragRef.current;
    if (!current || current.pointerId !== event.pointerId) return;
    cancelDrag();
    if (current.target !== current.from) commitOrder(move(shown, current.from, current.target), current.id);
  };

  const onGripCancel = () => {
    if (!dragRef.current) return;
    cancelDrag();
    onCancelled();
  };

  useEffect(
    () => () => {
      if (frame.current !== null) cancelAnimationFrame(frame.current);
    },
    [],
  );

  return {
    listRef,
    rows,
    grips,
    drag,
    active: () => dragRef.current !== null,
    cancelDrag,
    offset: drag ? dragOffset(drag) : 0,
    onGripDown,
    onGripMove,
    onGripUp,
    onGripCancel,
    keyboardMove,
  };
}

export type AccountDrag = ReturnType<typeof useAccountDrag>;
