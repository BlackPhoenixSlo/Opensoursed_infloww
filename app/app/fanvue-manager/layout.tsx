import { FanvueManagerShell } from "@/components/fanvue-manager/FanvueManagerShell";

export default function FanvueManagerLayout({ children }: { children: React.ReactNode }) {
  return <FanvueManagerShell>{children}</FanvueManagerShell>;
}
