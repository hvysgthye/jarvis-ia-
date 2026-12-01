import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "JARVIS IA — Mission Command Console",
  description: "Consola operacional en tiempo real para misiones cognitivas JARVIS IA (Gemini + Ollama, ADR-002, Skills & MCP)",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="es">
      <body>{children}</body>
    </html>
  );
}
