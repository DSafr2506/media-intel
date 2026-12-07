# Файлы GitHub Actions

Их место — папка `.github` в корне репозитория. Чтобы перенести:

```bash
cd ~/Projects/media-intel
mkdir -p .github && cp -R deploy/github/. .github/ && rm .github/README.md
```

`workflows/ci.yml` — проверки на каждый PR и пуш, выкладка на GitHub Pages из main.
`dependabot.yml` — еженедельные предложения обновлений.
