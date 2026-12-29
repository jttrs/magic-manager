import { useLayoutEffect, useState } from 'react';
import { fitColumns, fitCount, type FitSize } from '../../core/fit';

/** How many list items fit the box `measure` is put on (as its ref), and in how many columns; re-measured as
 *  the box changes size. */
export function useFit(size: FitSize) {
  const [el, measure] = useState<HTMLElement | null>(null);
  const [box, setBox] = useState({ width: 0, height: 0 });
  useLayoutEffect(() => {
    if (!el) return;
    const read = () => setBox((b) => (b.width === el.clientWidth && b.height === el.clientHeight ? b : { width: el.clientWidth, height: el.clientHeight }));
    read();
    const watch = new ResizeObserver(read);
    watch.observe(el);
    return () => watch.disconnect();
  }, [el]);
  return { measure, count: fitCount(box.width, box.height, size), columns: fitColumns(box.width, size) };
}
