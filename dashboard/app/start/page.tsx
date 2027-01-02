import type { Metadata } from "next";
import { ClientOnly } from "@/components/ClientOnly";
import { StartRun } from "@/components/StartRun";

export const metadata: Metadata = { title: "Start a run" };

export default function Page() {
  return (
    <ClientOnly>
      <StartRun />
    </ClientOnly>
  );
}
