// Aide complète : un manuel en chapitres, illustré par des captures de l'application
// (public/help/*.jpg). Navigation : liste à gauche, Précédent / Suivant, flèches du clavier.
import { ICON } from "./icons";

interface Chapter { id: string; title: string; img?: string; body: string }

const kbd = (k: string) => `<kbd>${k}</kbd>`;
const VEH = [
  ["fuel", "Camion-citerne", "Avitaille l'avion en carburant. Se gare devant l'aile droite et déroule son tuyau jusqu'à l'aile."],
  ["baggage", "Tracteur à bagages", "Décharge puis recharge les soutes. Tire trois chariots de valises qui suivent l'attelage dans les virages."],
  ["catering", "Camion catering", "Livre les repas : son caisson monte sur des ciseaux jusqu'à la porte arrière droite."],
  ["cleaning", "Fourgon de nettoyage", "Amène l'équipe qui nettoie la cabine, par la porte arrière gauche."],
  ["maintenance", "Fourgon de maintenance", "Contrôle technique avant le départ, près du réacteur gauche."],
  ["tractor", "Tracteur de repoussage", "S'accroche au train avant et repousse l'avion jusqu'à la voie de circulation."],
] as const;

const CHAPTERS: Chapter[] = [
  {
    id: "welcome", title: "Bienvenue", img: "overview",
    body: `<p>Vous êtes à la tour de contrôle d'un <b>aéroport simulé</b> : 10 portes, une piste de 1,5 km, 19 véhicules de piste et plusieurs centaines de personnes. Les avions arrivent, sont servis au sol puis repartent, en continu.</p>
      <p>Le système est <b>temps réel</b> : chaque avion doit quitter sa porte avant son heure de départ. Un <b>dispatcher</b> décide quel véhicule va servir quel avion, aidé par un <b>modèle d'IA</b> qui prédit le risque de départ raté.</p>
      <p>Votre rôle : observer, perturber (retards, pannes, alertes) et comparer les politiques de décision. Ce manuel explique tout ce qui est à l'écran.</p>`,
  },
  {
    id: "camera", title: "Se déplacer dans la scène", img: "scene",
    body: `<ul>
        <li><b>Tourner</b> : glisser avec le bouton gauche.</li>
        <li><b>Se déplacer</b> : glisser avec le bouton droit (ou deux doigts).</li>
        <li><b>Zoomer</b> : molette.</li>
        <li><b>Avancer au clavier</b> : flèches ${kbd("↑")} ${kbd("↓")} ${kbd("←")} ${kbd("→")} (dans l'axe de la caméra) ; maintenir ${kbd("Maj")} pour aller trois fois plus vite.</li>
        <li><b>Vues prêtes</b> : ${kbd("1")} vue générale, ${kbd("2")} les portes, ${kbd("3")} la piste (aussi en bas à gauche).</li>
        <li><b>Suivre</b> un avion ou un véhicule : bouton <i>Suivre</i> de sa fiche, la caméra l'accompagne.</li>
        <li><b>Vue dégagée</b> : ${kbd("U")} masque toute l'interface (panneaux, étiquettes, anneaux) ; ${kbd("U")} de nouveau la réaffiche.</li>
      </ul>
      <p>Le ciel suit l'heure de la simulation : aube, midi, crépuscule, nuit. La nuit, le balisage de piste, les vitres du terminal et les feux des avions s'allument. Le menu <b>☀ Auto</b> de la barre du haut force un moment de la journée.</p>`,
  },
  {
    id: "aircraft", title: "Les avions", img: "aircraft",
    body: `<p>Chaque avion porte une <b>étiquette</b> : numéro de vol, porte, risque IA. La barre à gauche de l'étiquette et l'<b>anneau au sol</b> prennent la couleur du risque :</p>
      <ul>
        <li><span class="dot" style="--c:#3fb27f"></span> moins de 30 % : tout va bien ;</li>
        <li><span class="dot" style="--c:#e8a33a"></span> 30 à 70 % : à surveiller ;</li>
        <li><span class="dot" style="--c:#e5484d"></span> plus de 70 % : risque de départ raté, l'anneau pulse.</li>
      </ul>
      <p>Cycle d'un avion : approche et atterrissage, roulage jusqu'à la porte (un placeur le guide), opérations au sol, repoussage, roulage, attente au point d'arrêt si la piste est occupée, décollage.</p>`,
  },
  {
    id: "aircraft-card", title: "La fiche d'un avion", img: "aircraft-card",
    body: `<p><b>Cliquez</b> un avion (ou son étiquette, ou sa ligne dans le tableau des départs) pour ouvrir sa fiche :</p>
      <ul>
        <li><b>Départ prévu</b> : l'échéance temps réel (off-block) ;</li>
        <li><b>Risque IA</b> et <b>marge</b> : temps restant une fois toutes les opérations finies ;</li>
        <li>les <b>9 opérations au sol</b> (débarquement, bagages, nettoyage, catering, carburant, contrôle, embarquement, repoussage) avec leur état et le véhicule affecté : cliquez-le pour aller dessus.</li>
      </ul>
      <p>Actions : <i>Suivre</i>, <i>Alerte maintenance</i> (+8 min de contrôle), <i>Alerte sécurité</i> (arrêt des opérations de la porte).</p>`,
  },
  {
    id: "vehicles", title: "Les véhicules",
    body: `<div class="vgrid">${VEH.map(([k, n, d]) => `<figure><img src="help/v-${k}.jpg" alt="${n}" loading="lazy"><figcaption><b>${n}</b><span>${d}</span></figcaption></figure>`).join("")}</div>
      <p>Les véhicules roulent sur les routes de service (à droite), ralentissent dans les virages et <b>reculent</b> pour se dégager de l'avion. Gyrophare orange quand ils roulent, feux blancs de recul en marche arrière.</p>`,
  },
  {
    id: "vehicle-card", title: "La fiche d'un véhicule", img: "vehicle-card",
    body: `<p>Cliquez un véhicule pour savoir <b>qui il est et pour qui il travaille</b> :</p>
      <ul>
        <li>son état : au dépôt, en route vers une porte, en service, recule, retour au dépôt, en panne ;</li>
        <li>sa vitesse, sa mission, son temps d'arrivée, le nombre de services effectués ;</li>
        <li>l'<b>avion servi</b> et l'avancement du travail ;</li>
        <li>les <b>vols qui attendent ce type de véhicule</b> : c'est la file que le dispatcher doit ordonner.</li>
      </ul>
      <p>Actions : <i>Suivre</i> et <i>Déclarer une panne</i> (immobilisé 30 min, son travail repart dans la file).</p>`,
  },
  {
    id: "people", title: "Les personnes", img: "people",
    body: `<ul>
        <li><b>Équipes au sol</b> en gilet orange ou vert fluo autour des avions : plus il y a d'opérations en cours, plus elles sont nombreuses.</li>
        <li><b>Placeur</b> avec ses bâtons orange quand un avion rejoint sa porte.</li>
        <li><b>Passagers</b> dans le terminal vitré (sur les deux niveaux) et entre le parking et les portes, souvent avec une valise.</li>
        <li>Les <b>voitures</b> déposent les passagers devant l'aérogare.</li>
      </ul>
      <p>Le compteur <i>Personnes</i> en bas à gauche donne le total.</p>`,
  },
  {
    id: "tools", title: "Les outils", img: "dock",
    body: `<p>Le dock en bas fonctionne comme dans un jeu de gestion : <b>choisissez un outil, puis cliquez la cible</b> dans la scène. Un bandeau rappelle quoi faire, ${kbd("Échap")} annule.</p>
      <table class="keys">
        <tr><td>${ICON.select}</td><td>${kbd("V")}</td><td><b>Sélection</b> : ouvrir la fiche de ce qu'on clique.</td></tr>
        <tr><td>${ICON.delay}</td><td>${kbd("R")}</td><td><b>Retarder</b> un vol attendu de +10, +20 ou +30 min (l'heure de départ ne bouge pas : la marge fond).</td></tr>
        <tr><td>${ICON.gate}</td><td>${kbd("F")}</td><td><b>Fermer une porte</b> 20 min : les vols attendus sont réaffectés.</td></tr>
        <tr><td>${ICON.alert}</td><td>${kbd("A")}</td><td><b>Alerte sécurité</b> sur une porte : toutes ses opérations s'arrêtent 2 min, priorité absolue.</td></tr>
        <tr><td>${ICON.wrench}</td><td>${kbd("P")}</td><td><b>Panne</b> : cliquez un véhicule pour l'immobiliser.</td></tr>
        <tr><td>${ICON.check}</td><td>${kbd("M")}</td><td><b>Maintenance</b> : cliquez un avion à sa porte, son contrôle dure 8 min de plus.</td></tr>
        <tr><td>${ICON.plane}</td><td>${kbd("N")}</td><td><b>Avion</b> : cliquez une porte, un nouveau vol y arrive dès qu'elle est libre.</td></tr>
        <tr><td>${ICON.play}</td><td>${kbd("T")}</td><td><b>Scénario TU701</b> du sujet : retard de 25 min, sa porte fermée, puis une alerte sécurité.</td></tr>
      </table>`,
  },
  {
    id: "departures", title: "Le tableau des départs", img: "departures",
    body: `<p>Le panneau de gauche liste les vols par heure de départ :</p>
      <ul>
        <li><b>Vol, porte, départ</b> prévu et <b>statut</b> (attendu, au contact, repoussage, roulage, parti) ;</li>
        <li><b>Risque IA</b> en barre et en pourcentage ;</li>
        <li>les 9 pastilles des opérations : <span class="pipx"></span> à faire, <span class="pipx w"></span> attend un véhicule, <span class="pipx r"></span> en cours, <span class="pipx d"></span> terminée, <span class="pipx l"></span> hors délai ;</li>
        <li>la <b>marge</b>, en rouge quand elle devient négative.</li>
      </ul>
      <p>Cliquez une ligne pour centrer la caméra sur l'avion. Le bouton <b>‹</b> replie le panneau ; l'onglet <i>Départs</i> sur le bord le rouvre.</p>`,
  },
  {
    id: "journal", title: "Le journal et le réseau", img: "journal",
    body: `<p>Le panneau de droite montre les <b>messages échangés entre les nœuds</b> du système distribué, avec l'heure, le trajet (par exemple <code>D→E</code>) et la latence :</p>
      <ul>
        <li><b>A</b> vols (événements), <b>E</b> terrain (moteur), <b>B</b> suivi des rotations, <b>C</b> IA (risque), <b>D</b> décision (dispatcher), <b>G</b> passerelle vers ce navigateur ;</li>
        <li>chaque attribution affiche la <b>raison</b> de la décision (politique, risque, marge, score) ;</li>
        <li>une ligne qui concerne un vol, un véhicule ou une porte est cliquable.</li>
      </ul>
      <p>En bas, la <b>vue réseau</b> anime chaque message d'un nœud à l'autre. <i>tout</i> affiche aussi les messages techniques.</p>`,
  },
  {
    id: "topbar", title: "Le temps et la politique", img: "topbar",
    body: `<ul>
        <li><b>Horloge</b> de la simulation et moment de la journée.</li>
        <li><b>Pause</b> (${kbd("Espace")}) et <b>vitesse</b> : ×1 temps réel, ×10, ×60, ×300 (une journée en moins de 5 min).</li>
        <li><b>Politique du dispatcher</b>, à comparer :
          <ul>
            <li><b>FCFS</b> : premier arrivé, premier servi ;</li>
            <li><b>MARGIN</b> : l'avion qui a le moins de marge d'abord ;</li>
            <li><b>AI</b> : combine le risque prédit par l'IA et la marge.</li>
          </ul></li>
        <li><b>☀ Ciel</b> : suit l'horloge ou force aube, midi, crépuscule, nuit.</li>
        <li><b>Badge à gauche</b>, à côté du nom : <b style="color:var(--ok)">Live</b> = système distribué réel (nœuds A à E via la passerelle, adresse avec <code>?live</code>) ; <b style="color:var(--warn)">Simulateur</b> = simulateur interne du navigateur, sans les nœuds.</li>
      </ul>
      <p>Les alertes sécurité passent toujours en premier, quelle que soit la politique : l'IA aide à décider, elle ne remplace pas les règles de sécurité.</p>`,
  },
  {
    id: "metrics", title: "Les indicateurs", img: "metrics",
    body: `<ul>
        <li><b>Personnes</b> visibles, départs <b>à l'heure</b> et <b>ratés</b>, <b>retard cumulé</b> ;</li>
        <li><b>Décision</b> : temps moyen de calcul du dispatcher ;</li>
        <li>pour chaque type de véhicule : disponibles sur total, une case par véhicule (colorée s'il travaille, grise s'il est en panne) et la <b>file</b> de vols qui l'attendent.</li>
      </ul>
      <p>Essayez : passez en <b>FCFS</b>, lancez le scénario, puis comparez les départs ratés avec <b>AI</b>.</p>`,
  },
  {
    id: "sched", title: "Ordonnancement RM, DM, EDF", img: "sched",
    body: `<p>Le bouton <b>Ordonnancement</b> de la barre du haut (ou ${kbd("O")}) ouvre le diagramme de Gantt des tâches temps réel, calculé par le même algorithme que <code>rt/sched_sim.py</code> : un processeur, préemption, pas de 1 ms.</p>
      <ul>
        <li><b>Jeu de tâches</b> : l'exemple du sujet, (a) où RM échoue et EDF réussit, (b) une alerte à échéance courte (D &lt; T) que RM rate et que DM tient, (c) un jeu chargé.</li>
        <li><b>Modifier</b> C, T ou D directement dans le tableau, ajouter ou supprimer une tâche : tout est recalculé.</li>
        <li><b>RM</b>, <b>DM</b>, <b>EDF</b> ou <b>Comparer</b> les trois l'un au-dessus de l'autre.</li>
        <li>Sur le diagramme : flèche montante = arrivée, flèche descendante = échéance, en <b style="color:var(--danger)">rouge</b> si elle est ratée. Survolez un bloc pour ses dates.</li>
        <li><b>Analyse théorique</b> à gauche : utilisation U, borne de Liu et Layland, temps de réponse RTA en RM et en DM, test exact d'EDF.</li>
      </ul>`,
  },
  {
    id: "keys", title: "Raccourcis clavier",
    body: `<table class="keys">
        <tr><td>${kbd("Espace")}</td><td>pause / reprise</td></tr>
        <tr><td>${kbd("1")} ${kbd("2")} ${kbd("3")}</td><td>vue générale, portes, piste</td></tr>
        <tr><td>${kbd("↑")} ${kbd("↓")} ${kbd("←")} ${kbd("→")}</td><td>déplacer la caméra (avec ${kbd("Maj")} : plus vite)</td></tr>
        <tr><td>${kbd("V")} ${kbd("R")} ${kbd("F")} ${kbd("A")} ${kbd("P")} ${kbd("M")} ${kbd("N")} ${kbd("T")}</td><td>outils : sélection, retarder, fermer, alerte, panne, maintenance, avion, scénario</td></tr>
        <tr><td>${kbd("Échap")}</td><td>annuler l'outil, puis fermer la fiche</td></tr>
        <tr><td>${kbd("H")}</td><td>ouvrir ou fermer cette aide</td></tr>
        <tr><td>${kbd("O")}</td><td>ouvrir ou fermer le diagramme d'ordonnancement RM / DM / EDF</td></tr>
        <tr><td>${kbd("←")} ${kbd("→")}</td><td>chapitre précédent / suivant (dans l'aide)</td></tr>
        <tr><td>${kbd("U")}</td><td>masquer / réafficher toute l'interface (vue 3D seule, plein écran)</td></tr>
        <tr><td>${kbd("I")}</td><td>afficher les images par seconde</td></tr>
      </table>`,
  },
];

export class Help {
  private el = document.getElementById("help")!;
  private i = 0;

  constructor() {
    this.el.innerHTML = `
      <div class="help-card" role="dialog" aria-modal="true" aria-labelledby="help-title">
        <nav class="help-nav" aria-label="Chapitres">
          <div class="help-brand">Manuel</div>
          <ol>${CHAPTERS.map((c, k) => `<li><button data-ch="${k}">${c.title}</button></li>`).join("")}</ol>
        </nav>
        <section class="help-main">
          <header><h2 id="help-title"></h2><button class="ins-close" data-help-close aria-label="Fermer l'aide">×</button></header>
          <div class="help-content"></div>
          <footer>
            <button class="btn" data-step="-1">‹ Précédent</button>
            <span class="help-dots"></span>
            <button class="btn primary" data-step="1">Suivant ›</button>
          </footer>
        </section>
      </div>`;
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-help-close]")) return this.toggle(false);
      const ch = t.closest<HTMLElement>("[data-ch]");
      if (ch) return this.go(Number(ch.dataset.ch));
      const st = t.closest<HTMLElement>("[data-step]");
      if (st) {
        const n = this.i + Number(st.dataset.step);
        if (n >= CHAPTERS.length) this.toggle(false); else this.go(Math.max(0, n));
      }
    });
    window.addEventListener("keydown", (e) => {
      if (this.el.hidden) return;
      if (e.key === "ArrowRight") { e.preventDefault(); this.go(Math.min(CHAPTERS.length - 1, this.i + 1)); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); this.go(Math.max(0, this.i - 1)); }
    });
    this.go(0);
  }

  get open() { return this.el.hidden !== true; }

  toggle(on = !this.open) {
    this.el.hidden = !on;
    try { localStorage.setItem("sa-help-seen", "1"); } catch { /* stockage indisponible */ }
  }

  go(i: number) {
    this.i = i;
    const c = CHAPTERS[i];
    this.el.querySelector("#help-title")!.textContent = c.title;
    this.el.querySelector(".help-content")!.innerHTML =
      (c.img ? `<figure class="shot"><img src="help/${c.img}.jpg" alt="Capture : ${c.title}"></figure>` : "") + `<div class="help-text">${c.body}</div>`;
    this.el.querySelectorAll<HTMLElement>("[data-ch]").forEach((b, k) => b.setAttribute("aria-current", String(k === i)));
    this.el.querySelector(".help-dots")!.textContent = `${i + 1} / ${CHAPTERS.length}`;
    const next = this.el.querySelector<HTMLElement>('[data-step="1"]')!;
    next.textContent = i === CHAPTERS.length - 1 ? "Terminer" : "Suivant ›";
    (this.el.querySelector<HTMLElement>('[data-step="-1"]')!).style.visibility = i === 0 ? "hidden" : "visible";
    const content = this.el.querySelector<HTMLElement>(".help-content")!;
    content.scrollTop = 0;
    content.classList.remove("wide");
    // image large (vue d'ensemble, scène) : au-dessus du texte ; image haute (panneaux) : à côté
    const img = content.querySelector<HTMLImageElement>(".shot img");
    const place = () => { if (img && img.naturalWidth / Math.max(1, img.naturalHeight) > 1.45) content.classList.add("wide"); };
    if (img) { if (img.complete) place(); else img.addEventListener("load", place, { once: true }); }
  }
}
