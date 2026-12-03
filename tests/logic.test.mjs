// Tests de la logique pure de l'extension (aucune dépendance GNOME).
import {test} from 'node:test';
import assert from 'node:assert/strict';

import {
    isDenied,
    isBadSettings,
    stateFromStatus,
    parseTorCheck,
    versionLabel,
} from '../src/extension/logic.js';

test('isDenied : pkexec annulé (126), refusé (127) ou introuvable (-1)', () => {
    assert.equal(isDenied(126), true);
    assert.equal(isDenied(127), true);
    assert.equal(isDenied(-1), true);
});

test('isDenied : les codes du helper ne sont pas des refus', () => {
    for (const code of [0, 2, 3, 64])
        assert.equal(isDenied(code), false);
});

test('isBadSettings : seul le code 4 du helper', () => {
    assert.equal(isBadSettings(4), true);
    for (const code of [0, 2, 3, 126, -1])
        assert.equal(isBadSettings(code), false);
});

test('stateFromStatus : codes du helper vers états', () => {
    assert.equal(stateFromStatus(0, 'OFF'), 'ON');
    assert.equal(stateFromStatus(2, 'ON'), 'OFF');
    assert.equal(stateFromStatus(3, 'ON'), 'ERROR');
});

test('stateFromStatus : code inconnu ou refus => état inchangé', () => {
    assert.equal(stateFromStatus(126, 'ON'), 'ON');
    assert.equal(stateFromStatus(-1, 'ERROR'), 'ERROR');
    assert.equal(stateFromStatus(42, 'OFF'), 'OFF');
});

test('parseTorCheck : réponse de check.torproject.org via Tor', () => {
    assert.deepEqual(
        parseTorCheck('{"IsTor":true,"IP":"185.220.101.1"}'),
        {isTor: true, ip: '185.220.101.1'});
});

test('parseTorCheck : réponse hors Tor', () => {
    assert.deepEqual(
        parseTorCheck('{"IsTor":false,"IP":"203.0.113.7"}'),
        {isTor: false, ip: '203.0.113.7'});
});

test('parseTorCheck : IsTor doit être strictement true', () => {
    assert.equal(parseTorCheck('{"IsTor":"yes","IP":"1.2.3.4"}').isTor, false);
});

test('parseTorCheck : corps invalide => null', () => {
    assert.equal(parseTorCheck('<html>oops</html>'), null);
    assert.equal(parseTorCheck(''), null);
    assert.equal(parseTorCheck('null'), null);
    assert.equal(parseTorCheck('[]'), null);
});

test('versionLabel : utilise version-name, sinon version', () => {
    assert.equal(versionLabel({'version-name': '1.0.0', version: 1}), 'torall v1.0.0');
    assert.equal(versionLabel({version: 3}), 'torall v3');
    assert.equal(versionLabel({}), 'torall');
});
