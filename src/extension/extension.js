// torall — extension GNOME Shell (format ESM, GNOME 45+).
// Indicateur dans la barre supérieure : bascule le routage transparent via Tor
// et reflète l'état par la couleur de l'icône.

import GObject from 'gi://GObject';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Soup from 'gi://Soup?version=3.0';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension, gettext as _} from 'resource:///org/gnome/shell/extensions/extension.js';

import {isDenied, isBadSettings, stateFromStatus, parseTorCheck, versionLabel} from './logic.js';

// Chemin absolu : c'est celui que la règle polkit autorise sans mot de passe.
const HELPER = '/usr/local/bin/torall-helper';
const POLL_INTERVAL_S = 5;                 // vérification périodique de l'état
const CHECK_URL = 'https://check.torproject.org/api/ip';
const CHECK_TIMEOUT_S = 30;
const TITLE = 'Tor All Traffic';

// États <-> présentation. La classe CSS porte la couleur (voir stylesheet.css).
const State = {
    OFF:      {icon: 'security-low-symbolic',      css: 'torall-off',      label: () => _('Tor : inactif')},
    STARTING: {icon: 'security-medium-symbolic',   css: 'torall-starting', label: () => _('Tor : démarrage…')},
    ON:       {icon: 'security-high-symbolic',     css: 'torall-on',       label: () => _('Tor : tout le trafic routé')},
    ERROR:    {icon: 'dialog-warning-symbolic',    css: 'torall-error',    label: () => _('Tor : erreur (trafic bloqué)')},
};

const TorAllIndicator = GObject.registerClass(
class TorAllIndicator extends PanelMenu.Button {
    _init(metadata, path) {
        super._init(0.0, TITLE);

        this._path = path;         // dossier de l'extension (contient ui/)

        this._busy = false;        // une action start/stop est en cours
        this._destroyed = false;

        this._icon = new St.Icon({style_class: 'system-status-icon torall-icon'});
        this.add_child(this._icon);

        this._statusItem = new PopupMenu.PopupMenuItem('', {reactive: false});
        this.menu.addMenuItem(this._statusItem);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        this._toggle = new PopupMenu.PopupSwitchMenuItem(_('Router via Tor'), false);
        this._toggle.connect('toggled', (_item, on) => this._onToggle(on));
        this.menu.addMenuItem(this._toggle);

        // Proposées uniquement en état ERROR.
        this._repairItem = this.menu.addAction(_('Réparer (relancer Tor)'), () => this._start());
        this._disableItem = this.menu.addAction(_('Désactiver (trafic direct)'), () => this._stop());

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._checkItem = this.menu.addAction(_('Vérifier la connexion'), () => this._checkConnection());
        this.menu.addAction(_('Réglages de Tor…'), () => this._openSettings());

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this.menu.addMenuItem(new PopupMenu.PopupMenuItem(versionLabel(metadata), {reactive: false}));

        this._setState('OFF');
        this._refresh(true);   // détecte un routage déjà actif au démarrage de l'extension
        this._pollId = GLib.timeout_add_seconds(
            GLib.PRIORITY_DEFAULT, POLL_INTERVAL_S, () => { this._refresh(false); return GLib.SOURCE_CONTINUE; });
    }

    _setState(name) {
        if (this._destroyed) return;
        this._state = name;
        const s = State[name];
        this._icon.icon_name = s.icon;
        for (const key of Object.keys(State))
            this._icon.remove_style_class_name(State[key].css);
        this._icon.add_style_class_name(s.css);
        this._statusItem.label.text = s.label();
        // Aligne l'interrupteur. Selon la version de GNOME, setToggleState émet
        // aussi 'toggled' : le drapeau évite de prendre cet alignement pour un clic.
        this._syncingToggle = true;
        this._toggle.setToggleState(name === 'ON' || name === 'STARTING');
        this._syncingToggle = false;
        this._toggle.setSensitive(!this._busy);
        this._repairItem.visible = name === 'ERROR';
        this._disableItem.visible = name === 'ERROR';
    }

    // Exécute le helper via pkexec ; renvoie le code de sortie (-1 si non lancé).
    _runHelper(action) {
        return new Promise(resolve => {
            let proc;
            try {
                proc = Gio.Subprocess.new(
                    ['pkexec', HELPER, action],
                    Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE);
            } catch (e) {
                console.error('torall: échec du lancement de pkexec', e);
                resolve(-1);
                return;
            }
            proc.wait_async(null, (p, res) => {
                try {
                    p.wait_finish(res);
                    resolve(p.get_if_exited() ? p.get_exit_status() : -1);
                } catch (e) {
                    console.error('torall: erreur d\'attente du helper', e);
                    resolve(-1);
                }
            });
        });
    }

    _notify(message) {
        if (!this._destroyed) Main.notify(TITLE, message);
    }

    _onToggle(on) {
        if (this._syncingToggle) return;
        if (on) this._start();
        else this._stop();
    }

    async _start() {
        if (this._busy) return;
        this._busy = true;
        this._setState('STARTING');
        const code = await this._runHelper('start');
        this._busy = false;
        if (code === 0) {
            this._setState('ON');
        } else if (isDenied(code)) {
            this._notify(_('Autorisation refusée — routage inchangé.'));
            await this._resync();
        } else {
            this._notify(isBadSettings(code)
                ? _('Réglages invalides — ouvrez « Réglages de Tor… » pour les corriger. Le trafic reste direct.')
                : _('Échec du démarrage de Tor — le trafic reste direct.'));
            await this._resync();
        }
    }

    async _stop() {
        if (this._busy) return;
        this._busy = true;
        this._toggle.setSensitive(false);
        const code = await this._runHelper('stop');
        this._busy = false;
        if (code === 0) {
            this._setState('OFF');
        } else {
            this._notify(_('Désactivation impossible — routage inchangé.'));
            await this._resync();
        }
    }

    // Réaligne l'UI sur l'état réel après une action qui n'a pas abouti.
    async _resync() {
        const code = await this._runHelper('status');
        this._setState(stateFromStatus(code, 'OFF'));
    }

    // Sonde l'état réel via `status` (nft exige root → passe par pkexec).
    // Hors sonde initiale, on n'interroge que lorsqu'un routage est censé être
    // actif, pour détecter une panne de Tor : inutile de solliciter pkexec à l'arrêt.
    async _refresh(initial) {
        if (this._busy) return;
        if (!initial && this._state !== 'ON' && this._state !== 'ERROR') return;
        const code = await this._runHelper('status');
        if (this._busy) return;   // une action a démarré pendant la sonde
        const next = stateFromStatus(code, this._state);
        if (next !== this._state) this._setState(next);
    }

    // Ouvre la page de réglages : un petit serveur local (python3) qui se lance à
    // la demande, ouvre le navigateur et s'arrête seul une fois la page fermée.
    _openSettings() {
        try {
            Gio.Subprocess.new(
                ['python3', '-B', `${this._path}/ui/server.py`, '--open'],
                Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE);
        } catch (e) {
            console.error('torall: échec du lancement des réglages', e);
            this._notify(_('Impossible d\'ouvrir les réglages : python3 est-il installé ?'));
        }
    }

    // Interroge check.torproject.org : confirme (ou non) la sortie par Tor.
    _checkConnection() {
        const session = new Soup.Session({timeout: CHECK_TIMEOUT_S});
        const message = Soup.Message.new('GET', CHECK_URL);
        session.send_and_read_async(message, GLib.PRIORITY_DEFAULT, null, (s, res) => {
            let result = null;
            try {
                const bytes = s.send_and_read_finish(res);
                if (message.get_status() === Soup.Status.OK)
                    result = parseTorCheck(new TextDecoder().decode(bytes.get_data()));
            } catch (e) {
                console.warn('torall: vérification impossible', e);
            }
            if (result === null)
                this._notify(_('Vérification impossible (réseau injoignable ?).'));
            else if (result.isTor)
                this._notify(_('✔ Connexion via Tor — IP de sortie : %s').replace('%s', result.ip));
            else
                this._notify(_('✘ Connexion directe, hors Tor — IP visible : %s').replace('%s', result.ip));
        });
    }

    destroy() {
        this._destroyed = true;
        if (this._pollId) { GLib.source_remove(this._pollId); this._pollId = null; }
        super.destroy();
    }
});

export default class TorAllExtension extends Extension {
    enable() {
        this._indicator = new TorAllIndicator(this.metadata, this.path);
        Main.panel.addToStatusArea('torall', this._indicator);
    }

    disable() {
        this._indicator?.destroy();
        this._indicator = null;
    }
}
