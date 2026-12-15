// Client web, page d'accueil minimale (S-W1a). Aucun HTML construit par concaténation : textContent seulement,
// car la politique de contenu exige les Trusted Types (require-trusted-types-for 'script').
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var deux = function (n) { return (n < 10 ? '0' : '') + n; };

  function horloge() {
    var d = new Date();
    var h = deux(d.getHours()) + ':' + deux(d.getMinutes());
    $('heure').textContent = h;
    $('heure').setAttribute('datetime', h);
    $('date-jour').textContent = d.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' });
    var soir = d.getHours() >= 20 || d.getHours() < 7;
    if (soir) { document.documentElement.setAttribute('data-ambiance', 'soir'); }
    else { document.documentElement.removeAttribute('data-ambiance'); }
  }

  function statut(texte, classe) {
    var s = $('statut');
    s.textContent = texte;
    s.className = 'pastille' + (classe ? ' pastille--' + classe : '');
  }

  function etat() {
    fetch('/api/etat', { credentials: 'same-origin', cache: 'no-store' }).then(function (r) {
      return r.ok ? r.json().then(function (j) { return { ok: true, wifi: !!(j && j.wifi) }; }, function () {
        return { ok: true, wifi: false };
      }) : { ok: false, wifi: false };
    }).then(function (r) {
      var connecte = r.ok;
      $('carte-appairage').hidden = connecte;
      $('carte-connecte').hidden = !connecte;
      // La barre du bas et les réglages ne servent qu'à un appareil appairé.
      $('onglets').hidden = !connecte;
      $('lien-reglages').hidden = !connecte || r.wifi;
      // Invité du Wi-Fi : ni journal ni réglages, l'appairage reste proposé pour devenir un vrai appareil.
      if (r.wifi) {
        var j = document.querySelector('#onglets a[href="/journal"]');
        if (j) { j.hidden = true; }
        $('carte-appairage').hidden = false;
      }
      // Client installable (S-W9) : la coquille n'est gardée hors ligne que pour un appareil appairé.
      if (connecte && !r.wifi && window.Client) { window.Client.installerHorsLigne(); }
      if (connecte && r.wifi) { statut('Invité du Wi-Fi', 'ok'); }
      else if (connecte) { statut('Connecté', 'ok'); }
      else { statut('Appareil non appairé', 'assistant'); }
    }).catch(function () {
      statut('Serveur injoignable', 'danger');
    });
  }

  horloge();
  setInterval(horloge, 15000);
  etat();
})();
