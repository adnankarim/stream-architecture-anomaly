import "../styles.css";

export const metadata = {
  title: "Factory Vision Monitoring",
  description: "Edge anomaly monitoring UI for the Factory Vision assignment"
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
