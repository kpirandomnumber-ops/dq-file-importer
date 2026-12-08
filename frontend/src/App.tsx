import { ConnectionsView } from "./components/ConnectionsView";
import { DatasetList } from "./components/DatasetList";
import { DatasetPage } from "./components/DatasetPage";
import { useHashRoute } from "./hooks";

export default function App() {
  const route = useHashRoute();
  const dsMatch = route.match(/^\/datasets\/([a-z0-9]+)/);
  let page;
  if (dsMatch) page = <DatasetPage key={dsMatch[1]} id={dsMatch[1]} />;
  else if (route.startsWith("/connections")) page = <ConnectionsView />;
  else page = <DatasetList />;

  return (
    <div className="app">
      <header>
        <a href="#/" className="brand">
          DQ File Importer
        </a>
        <nav>
          <a href="#/" className={!dsMatch && !route.startsWith("/connections") ? "active" : ""}>
            Dateien
          </a>
          <a href="#/connections" className={route.startsWith("/connections") ? "active" : ""}>
            Verbindungen
          </a>
        </nav>
      </header>
      <main>{page}</main>
    </div>
  );
}
