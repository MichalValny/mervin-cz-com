# Upload portal – setup

Webové nahrávání příspěvků je na `/upload/`. Po přihlášení uživatel vybere režim **Nový příspěvek**, **Upravit článek** nebo **Upravit galerie**; systém vytvoří **Pull Request** ke schválení.

Každý článek v `src/data/posts.json` má volitelné pole **`author`** (zobrazí se na kartě a v detailu jako „Autor: …“ jen když je vyplněné). Nové příspěvky mají ve formuláři výchozí autora **Mervin**; starší články z WordPressu mají autora prázdného, dokud ho nevyplníte úpravou.

## Účty

| Jméno | Heslo |
|-------|-------|
| `Michal` | nastavíte v secret `UPLOAD_PASSWORD_MICHAL` |
| `Horak` | nastavíte v secret `UPLOAD_PASSWORD_HORAK` |

**Hesla neukládejte do repozitáře.** Nastavte je jen v GitHub Secrets / AWS Lambda.

## 1. GitHub Secrets

V repozitáři **Settings → Secrets and variables → Actions**:

| Secret | Popis |
|--------|--------|
| `UPLOAD_PASSWORD_MICHAL` | Vaše upload heslo |
| `UPLOAD_PASSWORD_HORAK` | Heslo pro Hořáka |
| `UPLOAD_JWT_SECRET` | Náhodný řetězec (např. `openssl rand -hex 32`) |
| `UPLOAD_GITHUB_TOKEN` | GitHub PAT pro spuštění workflow a vytvoření PR (viz níže) |

### `UPLOAD_GITHUB_TOKEN` — povinná oprávnění

Token musí umět spustit GitHub event `repository_dispatch` typů **`process-upload`**, **`process-edit`** a **`process-edit-galleries`**. Bez toho `/complete` vrátí chybu 502.

Workflow `upload-post.yml` používá `UPLOAD_GITHUB_TOKEN` jako `GH_TOKEN` při `gh pr create` (s fallbackem na `github.token`, pokud secret chybí).

**Classic PAT** (doporučeno): scope `repo`

**Fine-grained PAT**:
- Repository: `MichalValny/mervin-cz-com`
- Permissions: **Contents: Read and write**, Metadata: Read, **Pull requests: Read and write**

Po změně tokenu znovu spusťte **Bootstrap AWS** — Lambda si načte novou hodnotu z secrets.

`AWS_DEPLOY_ACCESS_KEY_ID` a `AWS_DEPLOY_SECRET_ACCESS_KEY` (uživatel `mervin-cz-deploy`) se používají pro stažení fotek ze S3 ve workflow `upload-post.yml`.

## 2. GitHub Variables

**Settings → Secrets and variables → Actions → Variables**:

| Variable | Příklad |
|----------|---------|
| `PUBLIC_UPLOAD_API_URL` | volitelné – přepíše `src/data/upload-api.json` |
| `UPLOAD_S3_BUCKET` | `web-mervin-cz-com` (volitelné) |
| `UPLOAD_S3_PREFIX` | `uploads-staging` (volitelné) |
| `S3_BUCKET` | `web-mervin-cz-com` |

**Limit fotografií:** výchozí maximum je **200** fotek na jeden upload (součet všech galerií). V Lambda lze přepsat proměnnou prostředí `UPLOAD_MAX_FILES` (po změně znovu nasaďte upload API).

Správnou API URL z AWS zjistíte:

```bash
bash scripts/sync-upload-api-url.sh
```

Kompletní AWS setup (nový účet): viz [`AWS_SETUP.md`](AWS_SETUP.md).

## 3. Nasazení upload API

Upload API (Lambda + API Gateway) se nasadí automaticky při workflow **Bootstrap AWS** — viz [`AWS_SETUP.md`](AWS_SETUP.md).

Policy pro `mervin-cz-deploy` (včetně Lambda): [`docs/iam/mervin-cz-deploy-policy.json`](iam/mervin-cz-deploy-policy.json)

Ruční redeploy (volitelné):

```bash
export AWS_BOOTSTRAP_ACCESS_KEY_ID='…'   # nebo AWS_DEPLOY_* pro update kódu
export AWS_BOOTSTRAP_SECRET_ACCESS_KEY='…'
export UPLOAD_JWT_SECRET='…'
export UPLOAD_PASSWORD_MICHAL='…'
export UPLOAD_PASSWORD_HORAK='…'
export UPLOAD_GITHUB_TOKEN='ghp_…'
bash scripts/deploy-upload-api.sh
```

## 4. Nasazení webu

Při buildu se generuje `public/upload/posts-list.json` (seznam článků pro režim úpravy textu).

Po aktualizaci `src/data/upload-api.json` (nebo nastavení `PUBLIC_UPLOAD_API_URL`) pushněte do `main` – deploy workflow sestaví stránku `/upload/` s odkazem na API.

## Tok dat – nový příspěvek

1. Uživatel se přihlásí na `/upload/` a zvolí **Nový příspěvek**
2. Vyplní metadata (včetně autora), jednu nebo více galerií (každá s vlastními fotkami)
3. Frontend pošle metadata na API → dostane S3 presigned URL (`…/g1/`, `…/g2/`, …)
4. Fotky se nahrají přímo do S3 (`uploads-staging/{uuid}/`)
5. API spustí `repository_dispatch` **process-upload** → workflow `upload-post.yml`
6. Skript `scripts/process-upload.py` vytvoří článek, všechny galerie, otevře PR `Upload: {nadpis}`
7. Po merge PR proběhne běžný deploy na CloudFront

Starší uploady s jednou složkou `photos/` a polem `photoKeys` v `meta.json` zůstávají podporované.

## Tok dat – úprava článku

1. Režim **Upravit článek** na `/upload/`
2. Výběr článku ze seznamu (`/upload/posts-list.json`, včetně `author`, `date` a `text` pro předvyplnění editoru)
3. Úprava textu, autora a data (API stále používá `mode: "edit-text"` v `meta.json`, bez fotek)
4. `repository_dispatch` **process-edit** → stejný workflow, skript `scripts/process-edit.py`
5. Přepíše `src/content/posts/{slug}.html` a aktualizuje v `src/data/posts.json` excerpt, `author`, `date` a URL (`path`, `link`). Rubrika, nadpis a galerie zůstávají beze změny — galerie upravte v **Upravit galerie**.
6. PR: `Edit article: {název}`

**Poznámka:** změna data přesune článek na novou URL (`/rok/měsíc/den/slug/`). Stará adresa po deploy přestane fungovat, pokud nemáte redirect.

## Tok dat – úprava galerií

1. Režim **Upravit galerie** na `/upload/`
2. Výběr článku ze seznamu (`/upload/posts-list.json` včetně `localGalleries` u každého článku)
3. Označení stávajících galerií ke smazání a/nebo přidání nových galerií (název, volitelný slug, fotky)
4. API uloží `meta.json` s `mode: "edit-galleries"`, `deleteGallerySlugs` a případně nové galerie ve složkách `g1/`, `g2/`, …
5. `repository_dispatch` **process-edit-galleries** → workflow `upload-post.yml`, skript `scripts/process-edit-galleries.py`
6. Aktualizuje `src/data/posts.json` (`localGalleries`, `featuredImage`), přidá nebo odstraní složky v `public/galleries/` — **nemění** HTML text článku
7. PR: `Edit galleries: {název}`

Po změně v upload API (Lambda) znovu nasaďte **Bootstrap AWS** nebo `bash scripts/deploy-upload-api.sh`.

## Troubleshooting

| Chyba | Řešení |
|-------|--------|
| `Failed to fetch` / CORS při nahrávání fotek | S3 bucket nemá CORS pro `www.mervin-cz.com` — znovu spusťte **Bootstrap AWS** (nastaví CORS automaticky) |
| `Požadavek selhal` / 502 na `/complete` | `UPLOAD_GITHUB_TOKEN` nemá scope `repo` / Contents — vytvořte nový PAT a znovu spusťte **Bootstrap AWS** |
| `Nepodařilo se spojit s upload API` | Zkontrolujte `PUBLIC_UPLOAD_API_URL` a `src/data/upload-api.json` |
| Prázdný seznam článků v úpravě článku | Spusťte build (`npm run build`) nebo `python3 scripts/generate-upload-posts-list.py` |

## Schvalování

- Nový příspěvek: PR `Upload: {nadpis}`
- Úprava textu: PR `Edit text: {název}`
- Úprava galerií: PR `Edit galleries: {název}`

Sloučením PR se změny publikují.