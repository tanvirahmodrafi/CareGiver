import type { Metadata } from "next";
import { Public_Sans } from "next/font/google";
import { Sidebar } from "@/components/sidebar";
import "./globals.css";

const sans = Public_Sans({ subsets: ["latin"], variable: "--font-public-sans", display: "swap" });

export const metadata: Metadata = { title: "DocIntel", description: "Read, check and file invoices, receipts and spreadsheets." };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={sans.variable}>
      <body className="font-sans">
        <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-50 focus:rounded-md focus:bg-surface focus:px-3 focus:py-2">Skip to content</a>
        <div className="md:flex">
          <Sidebar />
          <main id="main" className="min-w-0 flex-1 px-5 pb-16 pt-6 md:px-10 md:pt-10">
            <div className="mx-auto max-w-[1180px]">{children}</div>
          </main>
        </div>
      </body>
    </html>
  );
}
