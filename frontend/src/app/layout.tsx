import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Shree Jalaram Seva Trust — Donation Receipt Processing",
  description: "Donation receipt processing and Excel donation book manager.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full flex flex-col bg-slate-50 text-slate-900">
        {children}
      </body>
    </html>
  );
}
