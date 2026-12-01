import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "AI Workflow Automation",
  description: "Runs, retries and outbound messages for webhook-driven AI workflows.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className="topbar">
          <Link href="/" className="brand">
            <span className="logo">⚡</span> Workflow Automation
          </Link>
          <span className="muted">signed webhooks · durable queue · AI steps</span>
        </header>
        <main className="page">{children}</main>
      </body>
    </html>
  );
}
