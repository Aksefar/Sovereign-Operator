# Følg en fejl gennem fire CI-kørsler

![Visning af det lokale dashboard i Grafana](visning.png)

## Åbn dashboardet

Start Docker Desktop eller Docker Engine med Compose. Kør følgende fra mappen `docs/grafana`.

```sh
docker compose up -d
```

Vent nogle sekunder og åbn [Grafana](http://127.0.0.1:3030/d/so-ci-pr2/ci?kiosk) i en browser på samme maskine. Adressen er kun tilgængelig på den maskine, hvor Docker kører. Første start kræver internet til at hente Grafana. Du kan også bare åbne billedet `visning.png`.

Brug `docker compose down` i samme mappe for at stoppe demoen. Den viser kun historiske data og kræver ingen adgangskoder. Behold den lokale portbinding.

## Prøv selv

1. **Dashboarding.** Kig på søjlerne. Hver søjle er én kørsel. Hvert job tester én kombination af Linux eller Windows med Python 3.11 eller 3.13. Se i tabellen, hvilket job der bestod i kørsel 2.
2. **Reporting.** Skriv en status for hele forløbet. Fx “Tre kørsler havde fejl. Ved sidste kørsel bestod alle fire job, og ændringen blev efterfølgende flettet ind i main.” Du kan hente talgrundlaget fra et panel via panelmenuen → Inspect → Data → Download CSV.
3. **Data mining.** Find de røde felter i kørsel 2 og 3. Sammenlign kolonnen `fejltrin` i `jobs.csv`. Alle tre røde felter går igen, men kun Linux med Python 3.13 fejlede på samme trin begge gange. Windows gik fra fejl i enhedstest til fejl under installation. Kig i GitHub-loggene for at finde årsagerne.

I anden kørsel understøttede Playwright-versionen ikke installation af den ønskede browser på Ubuntu 26.04. I tredje kørsel forhindrede sandbox-reglerne browseren i at starte. I fjerde kørsel brugte testen den installerede Chrome med sandboxen slået til og bestod. Det er for få observationer til at konkludere, at en bestemt Python-version generelt giver problemer.

## Hvor kommer tallene fra?

[PR #2](https://github.com/Aksefar/Sovereign-Operator/pull/2) havde fire undersøgte GitHub Actions-kørsler af typen `pull_request`. De tilsvarende push-kørsler er udeladt, så samme ændring ikke tælles to gange.

| Kørsel | Bestået | Fejl | Afbrudt |
| --- | ---: | ---: | ---: |
| [1](https://github.com/Aksefar/Sovereign-Operator/actions/runs/50290149700) | 0 | 1 | 3 |
| [2](https://github.com/Aksefar/Sovereign-Operator/actions/runs/50290481454) | 1 | 3 | 0 |
| [3](https://github.com/Aksefar/Sovereign-Operator/actions/runs/50291016445) | 1 | 3 | 0 |
| [4](https://github.com/Aksefar/Sovereign-Operator/actions/runs/50291590729) | 4 | 0 | 0 |

`jobs.csv` indeholder 16 job. Kør `python analyse.py` med Python 3.11+ for at gruppere job efter resultat og fejltrin og gendanne `dashboard/ci.json`. Forklaringerne er skrevet til netop disse kørsler. Grafanas indbyggede TestData-kilde læser de vedlagte CSV-værdier via CSV Content. Tallene er hentet fra GitHub. Demoen har ingen direkte forbindelse til nye kørsler og sender ingen automatiske rapporter.
