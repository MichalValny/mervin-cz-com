import crypto from 'node:crypto';
import { getConfig, validateConfig } from './config.mjs';
import { createSessionToken, readBearerToken, verifyCredentials, verifySessionToken } from './auth.mjs';
import { triggerProcessWorkflow } from './github.mjs';
import {
  buildGalleryPhotoKey,
  createPresignedPutUrl,
  getJson,
  objectExists,
  putJson,
  uploadPrefix,
} from './s3.mjs';
import { corsHeaders, jsonResponse } from './cors.mjs';

function parseBody(event) {
  if (!event.body) {
    return null;
  }
  const raw = event.isBase64Encoded
    ? Buffer.from(event.body, 'base64').toString('utf8')
    : event.body;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function getPath(event) {
  return event.rawPath ?? event.path ?? '/';
}

function requireUser(event, config) {
  const token = readBearerToken(event.headers ?? {});
  if (!token) {
    return { error: jsonResponse(401, { error: 'Chybí přihlášení.' }, event.headers?.origin, config.allowedOrigins) };
  }
  const username = verifySessionToken(token, config.jwtSecret);
  if (!username) {
    return { error: jsonResponse(401, { error: 'Platnost přihlášení vypršela. Přihlaste se znovu.' }, event.headers?.origin, config.allowedOrigins) };
  }
  return { username };
}

function validateFileEntry(file, config) {
  const name = String(file?.name ?? '').trim();
  const size = Number(file?.size ?? 0);
  const type = String(file?.type ?? '').trim();
  if (!name) {
    return { error: 'Každá fotografie musí mít název souboru.' };
  }
  if (!Number.isFinite(size) || size <= 0) {
    return { error: `Neplatná velikost souboru: ${name}` };
  }
  if (size > config.maxFileBytes) {
    return { error: `Soubor ${name} je příliš velký (max ${Math.round(config.maxFileBytes / (1024 * 1024))} MB).` };
  }
  if (!type.startsWith('image/')) {
    return { error: `Soubor ${name} není obrázek.` };
  }
  return {
    value: {
      name,
      size,
      type,
    },
  };
}

function normalizeGalleriesInput(body) {
  const galleriesInput = Array.isArray(body?.galleries) ? body.galleries : null;
  if (galleriesInput && galleriesInput.length > 0) {
    return galleriesInput.map((gallery) => ({
      galleryTitle: String(gallery?.galleryTitle ?? '').trim(),
      gallerySlug: String(gallery?.gallerySlug ?? '').trim(),
      files: Array.isArray(gallery?.files) ? gallery.files : [],
    }));
  }

  const legacyFiles = Array.isArray(body?.files) ? body.files : [];
  if (legacyFiles.length === 0) {
    return [];
  }

  const title = String(body?.title ?? '').trim();
  const galleryTitle = String(body?.galleryTitle ?? '').trim();
  return [
    {
      galleryTitle: galleryTitle || title,
      gallerySlug: '',
      files: legacyFiles,
    },
  ];
}

function validateSlugList(value, fieldName) {
  if (!Array.isArray(value)) {
    return { error: `Neplatný seznam ${fieldName}.` };
  }
  const slugs = [];
  for (const entry of value) {
    const slug = String(entry ?? '').trim();
    if (!slug) {
      continue;
    }
    if (!/^[a-z0-9][a-z0-9-]*$/.test(slug)) {
      return { error: `Neplatný slug galerie: ${slug}` };
    }
    slugs.push(slug);
  }
  return { value: slugs };
}

function validateNewGalleriesOnly(body, config) {
  const galleriesInput = Array.isArray(body?.galleries) ? body.galleries : [];
  if (galleriesInput.length === 0) {
    return { value: [] };
  }

  let totalFiles = 0;
  const normalizedGalleries = [];

  for (let galleryIndex = 0; galleryIndex < galleriesInput.length; galleryIndex += 1) {
    const gallery = galleriesInput[galleryIndex];
    const galleryTitle = String(gallery?.galleryTitle ?? '').trim();
    const gallerySlug = String(gallery?.gallerySlug ?? '').trim();
    const files = Array.isArray(gallery?.files) ? gallery.files : [];

    if (!galleryTitle) {
      return { error: `Nová galerie ${galleryIndex + 1} musí mít název.` };
    }
    if (files.length === 0) {
      return { error: `Nová galerie „${galleryTitle}“ musí mít alespoň jednu fotografii.` };
    }

    const normalizedFiles = [];
    for (const file of files) {
      const validated = validateFileEntry(file, config);
      if (validated.error) {
        return validated;
      }
      normalizedFiles.push(validated.value);
    }

    totalFiles += normalizedFiles.length;
    normalizedGalleries.push({
      galleryTitle,
      gallerySlug: gallerySlug || undefined,
      files: normalizedFiles,
    });
  }

  if (totalFiles > config.maxFiles) {
    return { error: `Maximum je ${config.maxFiles} fotografií celkem.` };
  }

  return { value: normalizedGalleries };
}

function validateEditGalleriesPayload(body, config) {
  const postSlug = String(body?.postSlug ?? '').trim();
  const title = String(body?.title ?? '').trim();
  const deleteParsed = validateSlugList(body?.deleteGallerySlugs, 'galerií ke smazání');
  if (deleteParsed.error) {
    return deleteParsed;
  }
  const newGalleries = validateNewGalleriesOnly(body, config);
  if (newGalleries.error) {
    return newGalleries;
  }

  if (!postSlug) {
    return { error: 'Vyberte článek k úpravě.' };
  }
  if (!/^[a-z0-9][a-z0-9-]*$/.test(postSlug)) {
    return { error: 'Neplatný identifikátor článku.' };
  }
  if (!title) {
    return { error: 'Chybí název článku pro PR.' };
  }
  if (deleteParsed.value.length === 0 && newGalleries.value.length === 0) {
    return { error: 'Označte galerie ke smazání nebo přidejte alespoň jednu novou galerii.' };
  }

  return {
    value: {
      mode: 'edit-galleries',
      postSlug,
      title,
      deleteGallerySlugs: deleteParsed.value,
      galleries: newGalleries.value,
    },
  };
}

function validateEditTextPayload(body) {
  const postSlug = String(body?.postSlug ?? '').trim();
  const text = String(body?.text ?? '').trim();
  const title = String(body?.title ?? '').trim();
  const date = String(body?.date ?? '').trim();
  const author = String(body?.author ?? '').trim();

  if (!postSlug) {
    return { error: 'Vyberte článek k úpravě.' };
  }
  if (!/^[a-z0-9][a-z0-9-]*$/.test(postSlug)) {
    return { error: 'Neplatný identifikátor článku.' };
  }
  if (!text) {
    return { error: 'Vyplňte text článku.' };
  }
  if (!title) {
    return { error: 'Chybí název článku pro PR.' };
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) {
    return { error: 'Vyplňte platné datum článku.' };
  }
  if (author.length > 80) {
    return { error: 'Jméno autora je příliš dlouhé (max. 80 znaků).' };
  }

  return {
    value: {
      mode: 'edit-text',
      postSlug,
      text,
      title,
      date,
      author,
    },
  };
}

function validateNewPostPayload(body, config) {
  const title = String(body?.title ?? '').trim();
  const categorySlug = String(body?.categorySlug ?? '').trim();
  const date = String(body?.date ?? '').trim();
  const text = String(body?.text ?? '').trim();
  const authorRaw = String(body?.author ?? '').trim();
  const author = authorRaw || 'Mervin';
  const galleries = normalizeGalleriesInput(body);

  if (!title || title.length < 3) {
    return { error: 'Vyplňte nadpis článku (alespoň 3 znaky).' };
  }
  if (!categorySlug) {
    return { error: 'Vyberte rubriku.' };
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) {
    return { error: 'Vyplňte platné datum.' };
  }
  if (!text) {
    return { error: 'Vyplňte text článku.' };
  }
  if (author.length > 80) {
    return { error: 'Jméno autora je příliš dlouhé (max. 80 znaků).' };
  }
  if (galleries.length === 0) {
    return { error: 'Přidejte alespoň jednu galerii.' };
  }

  let totalFiles = 0;
  const normalizedGalleries = [];

  for (let galleryIndex = 0; galleryIndex < galleries.length; galleryIndex += 1) {
    const gallery = galleries[galleryIndex];
    const galleryTitle = gallery.galleryTitle || `${title} — galerie ${galleryIndex + 1}`;
    const files = gallery.files;

    if (files.length === 0) {
      return { error: `Galerie „${galleryTitle}“ musí mít alespoň jednu fotografii.` };
    }

    const normalizedFiles = [];
    for (const file of files) {
      const validated = validateFileEntry(file, config);
      if (validated.error) {
        return validated;
      }
      normalizedFiles.push(validated.value);
    }

    totalFiles += normalizedFiles.length;
    normalizedGalleries.push({
      galleryTitle,
      gallerySlug: gallery.gallerySlug || undefined,
      files: normalizedFiles,
    });
  }

  if (totalFiles > config.maxFiles) {
    return { error: `Maximum je ${config.maxFiles} fotografií celkem.` };
  }

  return {
    value: {
      mode: 'new-post',
      title,
      categorySlug,
      date,
      author,
      text,
      galleries: normalizedGalleries,
    },
  };
}

function validatePreparePayload(body, config) {
  const mode = String(body?.mode ?? 'new-post').trim();
  if (mode === 'edit-text') {
    return validateEditTextPayload(body);
  }
  if (mode === 'edit-galleries') {
    return validateEditGalleriesPayload(body, config);
  }
  return validateNewPostPayload(body, config);
}

function collectPhotoKeysFromMeta(meta) {
  if (Array.isArray(meta.galleries) && meta.galleries.length > 0) {
    return meta.galleries.flatMap((gallery) => gallery.photoKeys ?? []);
  }
  return meta.photoKeys ?? [];
}

async function handleLogin(event, config) {
  const body = parseBody(event);
  const username = String(body?.username ?? '').trim();
  const password = String(body?.password ?? '');

  if (!verifyCredentials(username, password, config.passwords)) {
    return jsonResponse(401, { error: 'Neplatné jméno nebo heslo.' }, event.headers?.origin, config.allowedOrigins);
  }

  const token = createSessionToken(username, config.jwtSecret);
  return jsonResponse(200, {
    token,
    username,
    expiresInHours: 8,
  }, event.headers?.origin, config.allowedOrigins);
}

async function handlePrepare(event, config) {
  const auth = requireUser(event, config);
  if (auth.error) {
    return auth.error;
  }

  const body = parseBody(event);
  const validated = validatePreparePayload(body, config);
  if (validated.error) {
    return jsonResponse(400, { error: validated.error }, event.headers?.origin, config.allowedOrigins);
  }

  const uploadId = crypto.randomUUID();
  const prefix = uploadPrefix(config.prefix, uploadId);
  const metaKey = `${prefix}/meta.json`;

  if (validated.value.mode === 'edit-text') {
    const uploadMeta = {
      uploadId,
      author: auth.username,
      createdAt: new Date().toISOString(),
      storageBucket: config.bucket,
      storagePrefix: config.prefix,
      metaKey,
      status: 'preparing',
      ...validated.value,
    };
    await putJson(config.bucket, metaKey, uploadMeta);
    return jsonResponse(200, {
      uploadId,
      uploads: [],
      mode: 'edit-text',
    }, event.headers?.origin, config.allowedOrigins);
  }

  if (validated.value.mode === 'edit-galleries') {
    const uploadMeta = {
      uploadId,
      author: auth.username,
      createdAt: new Date().toISOString(),
      storageBucket: config.bucket,
      storagePrefix: config.prefix,
      metaKey,
      status: 'preparing',
      mode: 'edit-galleries',
      postSlug: validated.value.postSlug,
      title: validated.value.title,
      deleteGallerySlugs: validated.value.deleteGallerySlugs,
      galleries: [],
    };

    const uploads = [];
    const flatFiles = [];

    for (let galleryIndex = 0; galleryIndex < validated.value.galleries.length; galleryIndex += 1) {
      const gallery = validated.value.galleries[galleryIndex];
      const photoKeys = [];
      const galleryIndexOneBased = galleryIndex + 1;

      for (let photoIndex = 0; photoIndex < gallery.files.length; photoIndex += 1) {
        const file = gallery.files[photoIndex];
        const key = buildGalleryPhotoKey(config.prefix, uploadId, galleryIndexOneBased, photoIndex + 1, file.name);
        photoKeys.push(key);
        flatFiles.push(file);
        uploads.push({
          key,
          url: await createPresignedPutUrl(config.bucket, key, file.type),
          name: file.name,
          contentType: file.type,
          galleryIndex: galleryIndexOneBased,
          photoIndex: photoIndex + 1,
        });
      }

      uploadMeta.galleries.push({
        galleryTitle: gallery.galleryTitle,
        gallerySlug: gallery.gallerySlug,
        photoKeys,
      });
    }

    await putJson(config.bucket, metaKey, uploadMeta);

    return jsonResponse(200, {
      uploadId,
      uploads,
      mode: 'edit-galleries',
      fileCount: flatFiles.length,
    }, event.headers?.origin, config.allowedOrigins);
  }

  const uploadMeta = {
    uploadId,
    author: auth.username,
    createdAt: new Date().toISOString(),
    storageBucket: config.bucket,
    storagePrefix: config.prefix,
    metaKey,
    status: 'preparing',
    mode: 'new-post',
    title: validated.value.title,
    categorySlug: validated.value.categorySlug,
    date: validated.value.date,
    author: validated.value.author,
    text: validated.value.text,
    galleries: [],
  };

  const uploads = [];
  const flatFiles = [];

  for (let galleryIndex = 0; galleryIndex < validated.value.galleries.length; galleryIndex += 1) {
    const gallery = validated.value.galleries[galleryIndex];
    const photoKeys = [];
    const galleryIndexOneBased = galleryIndex + 1;

    for (let photoIndex = 0; photoIndex < gallery.files.length; photoIndex += 1) {
      const file = gallery.files[photoIndex];
      const key = buildGalleryPhotoKey(config.prefix, uploadId, galleryIndexOneBased, photoIndex + 1, file.name);
      photoKeys.push(key);
      flatFiles.push(file);
      uploads.push({
        key,
        url: await createPresignedPutUrl(config.bucket, key, file.type),
        name: file.name,
        contentType: file.type,
        galleryIndex: galleryIndexOneBased,
        photoIndex: photoIndex + 1,
      });
    }

    uploadMeta.galleries.push({
      galleryTitle: gallery.galleryTitle,
      gallerySlug: gallery.gallerySlug,
      photoKeys,
    });
  }

  await putJson(config.bucket, metaKey, uploadMeta);

  return jsonResponse(200, {
    uploadId,
    uploads,
    mode: 'new-post',
    fileCount: flatFiles.length,
  }, event.headers?.origin, config.allowedOrigins);
}

async function handleComplete(event, config) {
  const auth = requireUser(event, config);
  if (auth.error) {
    return auth.error;
  }

  const body = parseBody(event);
  const uploadId = String(body?.uploadId ?? '').trim();
  if (!uploadId) {
    return jsonResponse(400, { error: 'Chybí identifikátor uploadu.' }, event.headers?.origin, config.allowedOrigins);
  }

  const metaKey = `${uploadPrefix(config.prefix, uploadId)}/meta.json`;
  if (!(await objectExists(config.bucket, metaKey))) {
    return jsonResponse(404, { error: 'Upload nebyl nalezen.' }, event.headers?.origin, config.allowedOrigins);
  }

  const meta = await getJson(config.bucket, metaKey);
  if (meta.author !== auth.username) {
    return jsonResponse(403, { error: 'Nemáte oprávnění dokončit tento upload.' }, event.headers?.origin, config.allowedOrigins);
  }

  const mode = meta.mode ?? (meta.postSlug ? 'edit-text' : 'new-post');
  const photoKeys = collectPhotoKeysFromMeta(meta);

  if (photoKeys.length > 0) {
    for (const key of photoKeys) {
      if (!(await objectExists(config.bucket, key))) {
        return jsonResponse(400, { error: 'Některé fotografie ještě nebyly nahrány. Zkuste to znovu.' }, event.headers?.origin, config.allowedOrigins);
      }
    }
  }

  meta.completedAt = new Date().toISOString();
  meta.status = 'ready';
  meta.mode = mode;
  await putJson(config.bucket, metaKey, meta);

  let eventType = 'process-upload';
  if (mode === 'edit-text') {
    eventType = 'process-edit';
  } else if (mode === 'edit-galleries') {
    eventType = 'process-edit-galleries';
  }

  try {
    await triggerProcessWorkflow({
      token: config.githubToken,
      repo: config.githubRepo,
      uploadId,
      author: auth.username,
      eventType,
    });
  } catch (error) {
    console.error('GitHub workflow dispatch failed:', error);
    const message = error instanceof Error ? error.message : 'Nepodařilo se spustit GitHub workflow.';
    return jsonResponse(502, {
      error: 'Nepodařilo se odeslat příspěvek ke schválení. Zkontrolujte UPLOAD_GITHUB_TOKEN (scope repo) v GitHub Secrets a znovu spusťte Bootstrap AWS.',
      detail: message,
    }, event.headers?.origin, config.allowedOrigins);
  }

  let message = 'Příspěvek byl odeslán ke schválení. Po schválení se objeví na webu.';
  if (mode === 'edit-text') {
    message = 'Úprava článku byla odeslána ke schválení. Po schválení se změna objeví na webu.';
  } else if (mode === 'edit-galleries') {
    message = 'Úprava galerií byla odeslána ke schválení. Po schválení se změna objeví na webu.';
  }

  return jsonResponse(200, {
    ok: true,
    message,
    uploadId,
    mode,
  }, event.headers?.origin, config.allowedOrigins);
}

async function handleMe(event, config) {
  const auth = requireUser(event, config);
  if (auth.error) {
    return auth.error;
  }
  return jsonResponse(200, { username: auth.username }, event.headers?.origin, config.allowedOrigins);
}

export async function handler(event) {
  const config = getConfig();
  const origin = event.headers?.origin ?? event.headers?.Origin ?? '';
  const method = event.requestContext?.http?.method ?? event.httpMethod ?? 'GET';
  const path = getPath(event);

  try {
    return await routeRequest(event, config, origin, method, path);
  } catch (error) {
    console.error('Unhandled upload API error:', error);
    const message = error instanceof Error ? error.message : 'Neočekávaná chyba upload API.';
    return jsonResponse(500, {
      error: 'Interní chyba upload služby.',
      detail: message,
    }, origin, config.allowedOrigins);
  }
}

async function routeRequest(event, config, origin, method, path) {

  if (method === 'OPTIONS') {
    return {
      statusCode: 204,
      headers: corsHeaders(origin, config.allowedOrigins),
      body: '',
    };
  }

  const missing = validateConfig(config);
  if (missing.length > 0) {
    return jsonResponse(503, {
      error: 'Upload služba není nakonfigurovaná.',
      missing,
    }, origin, config.allowedOrigins);
  }

  if (path.endsWith('/login') && method === 'POST') {
    return handleLogin(event, config);
  }
  if (path.endsWith('/prepare') && method === 'POST') {
    return handlePrepare(event, config);
  }
  if (path.endsWith('/complete') && method === 'POST') {
    return handleComplete(event, config);
  }
  if (path.endsWith('/me') && method === 'GET') {
    return handleMe(event, config);
  }

  return jsonResponse(404, { error: 'Endpoint nenalezen.' }, origin, config.allowedOrigins);
}