import { useEffect, useState } from "react";

type Health = { state: "checking" } | { state: "online"; version: string } | { state: "offline" };

function useApiHealth(): Health {
  const [health, setHealth] = useState<Health>({ state: "checking" });

  useEffect(() => {
    let cancelled = false;
    fetch("/api/health")
      .then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const body = (await response.json()) as { version: string };
        if (!cancelled) setHealth({ state: "online", version: body.version });
      })
      .catch(() => {
        if (!cancelled) setHealth({ state: "offline" });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return health;
}

function statusText(health: Health): string {
  switch (health.state) {
    case "checking":
      return "Checking the API…";
    case "online":
      return `API online · v${health.version}`;
    case "offline":
      return "API unreachable";
  }
}

export default function App() {
  const health = useApiHealth();

  return (
    <main className="page">
      <h1>TMUTCD Navigator</h1>
      <p className="lede">
        Answers about the Texas Manual on Uniform Traffic Control Devices, each one cited to the
        manual.
      </p>
      <p className={`status status-${health.state}`} role="status">
        {statusText(health)}
      </p>
    </main>
  );
}
