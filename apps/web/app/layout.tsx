import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

const appName = process.env.NEXT_PUBLIC_APP_NAME ?? "Twiggy Genie";

export const metadata: Metadata = {
  title: `${appName} — AI-Native Food Ordering`,
  description:
    "Twiggy Genie is an AI-native food commerce platform designed for structured, verified, conversational ordering.",
};

interface RootLayoutProps {
  readonly children: ReactNode;
}

export default function RootLayout({ children }: RootLayoutProps) {
  return (
    <html lang="en">
      <body className="antialiased selection:bg-[var(--accent-soft)] selection:text-[var(--accent)]">
        <a href="#main-content" className="skip-link">
          Skip to main content
        </a>
        {children}
      </body>
    </html>
  );
}
