import { useEffect, useLayoutEffect, useRef } from 'react';
import { useEvent } from '../hooks';

type Selectable = HTMLElement & { selected: boolean };

/** mdui fires `change` for programmatic changes too; only report the ones the user made. */
function useUserToggle(selected: boolean, onToggle: (v: boolean) => void) {
  const ref = useRef<Selectable>(null);
  const prop = useRef(selected);
  useLayoutEffect(() => {
    prop.current = selected;
  });
  useEvent(ref, 'change', () => {
    const el = ref.current;
    if (el && el.selected !== prop.current) onToggle(el.selected);
  });
  return ref;
}

export function FilterChip({ selected, onToggle, children }: { selected: boolean; onToggle: (v: boolean) => void; children: React.ReactNode }) {
  const ref = useUserToggle(selected, onToggle);
  return (
    <mdui-chip ref={ref} variant="filter" selectable selected={selected}>
      {children}
    </mdui-chip>
  );
}

export function ToggleIcon({
  selected,
  onToggle,
  label,
  on,
  off,
}: {
  selected: boolean;
  onToggle: (v: boolean) => void;
  label: string;
  on: React.ReactNode;
  off?: React.ReactNode;
}) {
  const ref = useUserToggle(selected, onToggle);
  return (
    <mdui-button-icon ref={ref} selectable selected={selected} aria-label={label} title={label}>
      {off ?? on}
      <span slot="selected-icon" className="sel-icon">
        {on}
      </span>
    </mdui-button-icon>
  );
}

function same(a: string | string[], b: string | string[]) {
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((x) => b.includes(x));
  return a === b;
}

/** M3 segmented button (single or multi select) bound to a value. */
export function Segmented({
  value,
  options,
  onChange,
  multiple = false,
}: {
  value: string | string[];
  options: [string, string][];
  onChange: (v: string | string[]) => void;
  multiple?: boolean;
}) {
  const ref = useRef<HTMLElement & { value: string | string[] }>(null);
  const prop = useRef(value);
  useLayoutEffect(() => {
    prop.current = value;
  });
  useEvent(ref, 'change', () => {
    const el = ref.current;
    if (!el) return;
    const v = Array.isArray(el.value) ? [...el.value] : el.value;
    if (same(v, prop.current)) return; // our own programmatic update
    if (!multiple && !v) {
      el.value = prop.current; // single select never ends up empty
      return;
    }
    onChange(v);
  });
  useEffect(() => {
    const el = ref.current;
    if (el && !same(el.value, value)) el.value = Array.isArray(value) ? [...value] : value;
  }, [value]);
  return (
    <mdui-segmented-button-group ref={ref} selects={multiple ? 'multiple' : 'single'} className="seg">
      {options.map(([v, label]) => (
        <mdui-segmented-button key={v} value={v}>
          {label}
        </mdui-segmented-button>
      ))}
    </mdui-segmented-button-group>
  );
}
