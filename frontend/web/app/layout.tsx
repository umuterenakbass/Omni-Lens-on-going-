import React from 'react'
export const metadata = { title: 'OmniLens', description: 'Incident Intelligence' };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <head />
      <body style={{ margin: 0, fontFamily: 'system-ui, -apple-system, Segoe UI, Roboto' }}>{children}</body>
    </html>
  );
}
