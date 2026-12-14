import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { lazy, Suspense } from "react";
import { Preview } from "./product/Preview";
import { Product } from "./product/Product";
import "./ui/styles.css";

const Scenario = lazy(() => import("./ui/App").then(m => ({ default: m.App })));
const team = document.documentElement.dataset.mode === "team";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Suspense fallback="Загрузка…">
      {team ? <Product /> : location.search === "?scenario=legacy" ? <Scenario /> : <Preview />}
    </Suspense>
  </StrictMode>,
);
