import type { ReactNode } from "react";

type PlaceholderCardProps = {
  eyebrow: string;
  title: string;
  description: string;
  children?: ReactNode;
};

export function PlaceholderCard({ eyebrow, title, description, children }: PlaceholderCardProps) {
  return (
    <section className="rounded-xl border border-[#dce3ec] bg-white p-6 shadow-panel">
      <p className="text-xs font-semibold tracking-[0.12em] text-[#0d8d88]">{eyebrow}</p>
      <h2 className="mt-3 text-lg font-semibold text-[#16213a]">{title}</h2>
      <p className="mt-2 max-w-2xl text-sm leading-6 text-[#60708b]">{description}</p>
      {children ? <div className="mt-5">{children}</div> : null}
    </section>
  );
}
