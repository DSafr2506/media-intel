import type { Resolution } from "../domain/local-events";

const labels: Record<string, string> = {
  dates: "Даты в тексте", venues: "Площадки в тексте",
  start: "Начало", end: "Окончание", venue: "Площадка", address: "Адрес",
  city: "Город", country: "Страна", organizer: "Организатор", title: "Название",
  format: "Формат", status: "Статус", registration: "Регистрация",
};

export function Comparison({ report }: { report: Resolution }) {
  const { primary, secondary } = report;
  const pages = secondary ? [primary, secondary] : [primary];
  const issues = [...new Set([...report.reasons, ...(report.secondaryReasons ?? [])])];
  return (
    <div className="product-comparison">
      <p>{report.message} · {new Date(report.checkedAt).toLocaleDateString("ru-RU")}</p>
      <ul>{issues.map(issue => <li key={issue}>{issue}</li>)}</ul>
      {primary && (
        <table>
          <thead>
            <tr>
              <th scope="col">Сведения</th>
              {pages.map((page, i) => page && (
                <th scope="col" key={i}>
                  {page.url.startsWith("https://") && (
                    <a href={page.url} target="_blank" rel="noreferrer">
                      {i ? "Вторая страница" : "Анонс"} ↗
                    </a>
                  )}
                  <small>{new Date(page.observedAt).toLocaleString("ru-RU")}</small>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Object.entries(labels).map(([field, label]) => {
              if (!pages.some(page => page?.values[field]?.length)) return null;
              const conflict = report.differences?.includes(field) ||
                pages.some(page => (page?.values[field]?.length ?? 0) > 1);
              return (
                <tr key={field} className={conflict ? "different" : ""}>
                  <th scope="row">{label}{conflict && " · проверить"}</th>
                  {pages.map((page, i) => (
                    <td key={i}>{page?.values[field]?.join("\n") || "—"}</td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
