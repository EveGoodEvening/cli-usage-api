import type { Lang, ProviderId } from "../types";
import { useI18n } from "../i18n";
import { UI } from "../i18n/ui";
import { providerInfo } from "../semantics";

export type Filter = "all" | "attention" | ProviderId;

export interface FilterItem {
  value: Filter;
  label: string;
  count: number;
}

export function filterItems(
  total: number,
  providers: Array<{ provider: ProviderId; count: number }>,
  attention: number,
  lang: Lang = "zh",
): FilterItem[] {
  const ui = UI[lang];
  const items: FilterItem[] = [{ value: "all", label: ui.filterAll, count: total }];
  for (const { provider, count } of providers) {
    items.push({ value: provider, label: providerInfo(provider, lang).name, count });
  }
  if (attention > 0) items.push({ value: "attention", label: ui.filterAttention, count: attention });
  return items;
}

export function FilterBar({
  items,
  value,
  onChange,
}: {
  items: FilterItem[];
  value: Filter;
  onChange: (value: Filter) => void;
}) {
  const { ui } = useI18n();
  return (
    <div className="filter" role="tablist" aria-label={ui.filterAria}>
      {items.map((item) => {
        const active = item.value === value;
        return (
          <button
            key={item.value}
            type="button"
            role="tab"
            aria-selected={active}
            className={`filter__tab${active ? " is-active" : ""}${item.value === "attention" ? " filter__tab--attention" : ""}`}
            onClick={() => onChange(item.value)}
          >
            {item.label} <span className="filter__count">{item.count}</span>
          </button>
        );
      })}
    </div>
  );
}
