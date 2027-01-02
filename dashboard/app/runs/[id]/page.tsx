import type { Metadata } from "next";
import { ClientOnly } from "@/components/ClientOnly";
import { RunView } from "@/components/RunView";

export const metadata: Metadata = { title: "Run" };

export default async function Page({ params }: PageProps<"/runs/[id]">) {
  const { id } = await params;
  return (
    <ClientOnly>
      <RunView key={id} id={id} />
    </ClientOnly>
  );
}
