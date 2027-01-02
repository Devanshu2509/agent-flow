"use client";

import { ChevronLeft, ChevronRight, Search } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import { useQuickSearch } from "./QuickSearch";

interface Props {
  title: string;
  /** The page this one belongs to. */
  parent?: { href: string; label: string };
  /** Shows the search as a wide field instead of an icon. */
  wideSearch?: boolean;
  children?: ReactNode;
}

export function TopBar({ title, parent, wideSearch = false, children }: Props) {
  const openSearch = useQuickSearch();
  return (
    <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-line bg-page px-4 md:h-[58px] md:px-6">
      {parent && (
        <Link
          href={parent.href}
          aria-label={`Back to ${parent.label}`}
          className="-ml-2 flex items-center gap-2 p-1 text-muted hover:text-ink md:ml-0 md:p-0"
        >
          <ChevronLeft className="size-[22px] md:hidden" />
          <span className="hidden md:inline">{parent.label}</span>
          <ChevronRight className="hidden size-[15px] md:block" />
        </Link>
      )}
      <h1 className="mr-auto truncate text-[17px] font-semibold tracking-tight">{title}</h1>
      {wideSearch ? (
        <button
          type="button"
          onClick={openSearch}
          className="hidden h-[34px] w-[330px] items-center gap-2 rounded-[7px] border border-[#3b3b3b] bg-side pr-2 pl-3 text-muted hover:border-edge lg:flex"
        >
          <Search className="size-[15px]" />
          <span className="mr-auto">Find a run or do something</span>
          <kbd>Ctrl</kbd>
          <kbd className="-ml-1">K</kbd>
        </button>
      ) : null}
      <button
        type="button"
        onClick={openSearch}
        aria-label="Search"
        className={`flex shrink-0 items-center gap-1 rounded-md p-1.5 text-muted hover:text-ink ${wideSearch ? "lg:hidden" : ""}`}
      >
        <Search className="mr-1 size-5 md:size-4" />
        <kbd className="hidden md:inline">Ctrl</kbd>
        <kbd className="hidden md:inline">K</kbd>
      </button>
      {children}
    </header>
  );
}
