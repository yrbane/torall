// torall — logique pure de l'extension, sans dépendance GNOME (testable avec node).

// Codes de sortie du helper (voir torall-helper).
const HELPER_ON = 0;
const HELPER_OFF = 2;
const HELPER_ERROR = 3;
const HELPER_BAD_SETTINGS = 4;

// pkexec : 126 = autorisation annulée/refusée, 127 = échec d'authentification
// ou helper introuvable. -1 = le sous-processus n'a pas pu être lancé.
const DENIED_CODES = [-1, 126, 127];

/** Vrai si l'action n'a pas pu s'exécuter (refus polkit, pkexec absent…). */
export function isDenied(code) {
    return DENIED_CODES.includes(code);
}

/** Vrai si le helper a refusé de démarrer à cause du fichier de réglages. */
export function isBadSettings(code) {
    return code === HELPER_BAD_SETTINGS;
}

/** État correspondant au code de `status` ; inchangé si le code ne dit rien. */
export function stateFromStatus(code, current) {
    switch (code) {
    case HELPER_ON: return 'ON';
    case HELPER_OFF: return 'OFF';
    case HELPER_ERROR: return 'ERROR';
    default: return current;
    }
}

/**
 * Analyse la réponse JSON de https://check.torproject.org/api/ip.
 * Renvoie {isTor, ip} ou null si la réponse est inexploitable.
 */
export function parseTorCheck(body) {
    let data;
    try {
        data = JSON.parse(body);
    } catch {
        return null;
    }
    if (data === null || typeof data !== 'object' || Array.isArray(data))
        return null;
    return {isTor: data.IsTor === true, ip: String(data.IP ?? '')};
}

/** Libellé de version affiché dans le menu, d'après metadata.json. */
export function versionLabel(metadata) {
    const version = metadata['version-name'] ?? metadata.version;
    return version === undefined ? 'torall' : `torall v${version}`;
}
