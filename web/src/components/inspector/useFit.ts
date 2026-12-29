import { useLayoutEffect, useState } from 'react';
import { fitColumns, fitCount, pickFit, type FitSize } from '../../core/fit';

/** Sizes are given at the default text size; rows are set in rem, so they grow with the browser's. */
const textScale = () => parseFloat(getComputedStyle(document.documentElement).fontSize) / 16 || 1;

/** How many list items fit the box `measure` is put on (as its ref), and in how many columns; re-measured as
 *  the box changes size. Given several sizes (largest first), `size` is the one in use. */
export function useFit(...sizes: [FitSize, ...FitSize[]]) {
  const [el, measure] = useState<HTMLElement | null>(null);
  const [box, setBox] = useState({ width: 0, height: 0, scale: 1 });
  useLayoutEffect(() => {
    if (!el) return;
    const read = () => {
      const now = { width: el.clientWidth, height: el.clientHeight, scale: textScale() };
      setBox((b) => (b.width === now.width && b.height === now.height && b.scale === now.scale ? b : now));
    };
    read();
    const watch = new ResizeObserver(read);
    watch.observe(el);
    return () => watch.disconnect();
  }, [el]);
  const [width, height] = [box.width / box.scale, box.height / box.scale];
  const size = pickFit(height, sizes);
  return { measure, count: fitCount(width, height, sizes[size]!), columns: fitColumns(width, sizes[size]!), size };
}
