// torall — extension GNOME Shell (format ESM, GNOME 45+).
// Indicateur dans la barre supérieure : bascule le routage transparent via Tor
// et reflète l'état par la couleur de l'icône.

import GObject from 'gi://GObject';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension, gettext as _} from 'resource:///org/gnome/shell/extensions/extension.js';

const HELPER = 'torall-helper';           // résolu via PATH (installé dans /usr/local/bin)
const POLL_INTERVAL_S = 5;                 // vérification périodique de l'état

// États <-> présentation. La classe CSS porte la couleur (voir stylesheet.css).
const State = {
    OFF:      {icon: 'security-low-symbolic',      css: 'torall-off',      label: () => _('Tor : inactif')},
    STARTING: {icon: 'security-medium-symbolic',   css: 'torall-starting', label: () => _('Tor : démarrage…')},
    ON:       {icon: 'security-high-symbolic',     css: 'torall-on',       label: () => _('Tor : tout le trafic routé')},
    ERROR:    {icon: 'dialog-warning-symbolic',    css: 'torall-error',    label: () => _('Tor : erreur (trafic bloqué)')},
};

const TorAllIndicator = GObject.registerClass(
class TorAllIndicator extends PanelMenu.Button {
    _init() {
        super._init(0.0, 'Tor All Traffic');

        this._icon = new St.Icon({style_class: 'system-status-icon torall-icon'});
        this.add_child(this._icon);

        this._statusItem = new PopupMenu.PopupMenuItem('', {reactive: false});
        this.menu.addMenuItem(this._statusItem);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        this._toggle = new PopupMenu.PopupSwitchMenuItem(_('Router via Tor'), false);
        this._toggle.connect('toggled', (_item, on) => this._onToggle(on));
        this.menu.addMenuItem(this._toggle);

        this._setState('OFF');
        this._probeInitial();   // détecte un routage déjà actif au démarrage de l'extension
        this._pollId = GLib.timeout_add_seconds(
            GLib.PRIORITY_DEFAULT, POLL_INTERVAL_S, () => { this._refresh(); return GLib.SOURCE_CONTINUE; });
    }

    _setState(name) {
        this._state = name;
        const s = State[name];
        this._icon.icon_name = s.icon;
        for (const key of Object.keys(State))
            this._icon.remove_style_class_name(State[key].css);
        this._icon.add_style_class_name(s.css);
        this._statusItem.label.text = s.label();
        // Aligne l'interrupteur sans redéclencher 'toggled'.
        const shouldBeOn = name === 'ON' || name === 'STARTING';
        if (this._toggle.state !== shouldBeOn) this._toggle.setToggleState(shouldBeOn);
    }

    // Exécute le helper via pkexec ; renvoie le code de sortie.
    async _runHelper(action) {
        return new Promise((resolve) => {
            let proc;
            try {
                proc = Gio.Subprocess.new(
                    ['pkexec', HELPER, action],
                    Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
            } catch (e) {
                logError(e, 'torall: échec lancement pkexec');
                resolve(-1);
                return;
            }
            proc.communicate_utf8_async(null, null, (p, res) => {
                try {
                    p.communicate_utf8_finish(res);
                    resolve(p.get_exit_status());
                } catch (e) {
                    logError(e, 'torall: erreur communicate');
                    resolve(-1);
                }
            });
        });
    }

    async _onToggle(on) {
        if (on) {
            this._setState('STARTING');
            const code = await this._runHelper('start');
            this._setState(code === 0 ? 'ON' : (code === -1 ? 'OFF' : 'ERROR'));
            if (code !== 0 && code !== -1)
                Main.notify(_('Tor All Traffic'), _('Échec de l\'activation — trafic bloqué (fail-closed).'));
        } else {
            await this._runHelper('stop');
            this._setState('OFF');
        }
    }

    // Sonde une fois à l'activation, quel que soit l'état supposé.
    async _probeInitial() {
        const code = await this._runHelper('status');
        if (code === 0) this._setState('ON');
        else if (code === 3) this._setState('ERROR');
    }

    // Sonde l'état réel via `status`. status touche nft/pid → passe par pkexec.
    async _refresh() {
        // Sonde uniquement quand un routage est censé être actif, pour détecter
        // une panne de Tor (fail-closed). Inutile de solliciter pkexec à l'arrêt.
        if (this._state !== 'ON' && this._state !== 'ERROR') return;
        const code = await this._runHelper('status');
        if (code === 0) this._setState('ON');
        else if (code === 3) this._setState('ERROR');
        else if (code === 2) this._setState('OFF');
        // code -1 (pkexec annulé) : on ne change rien.
    }

    destroy() {
        if (this._pollId) { GLib.source_remove(this._pollId); this._pollId = null; }
        super.destroy();
    }
});

export default class TorAllExtension extends Extension {
    enable() {
        this._indicator = new TorAllIndicator();
        Main.panel.addToStatusArea('torall', this._indicator);
    }

    disable() {
        this._indicator?.destroy();
        this._indicator = null;
    }
}
