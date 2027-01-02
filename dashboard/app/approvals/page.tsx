import type { Metadata } from "next";
import { Approvals } from "@/components/Approvals";
import { ClientOnly } from "@/components/ClientOnly";

export const metadata: Metadata = { title: "Approvals" };

export default function Page() {
  return (
    <ClientOnly>
      <Approvals />
    </ClientOnly>
  );
}
