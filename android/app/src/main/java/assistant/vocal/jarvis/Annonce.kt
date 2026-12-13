package assistant.vocal.jarvis

import org.json.JSONObject

/**
 * Annonce émise par une automatisation de Home Assistant (0.57.0, serveur 0.63.0, voir poc/annonces.py). Le serveur
 * décide s'il faut la dire ([voix], faux pendant le silence de la nuit) et combien de temps l'afficher ([dureeMs]).
 * Logique pure, testée sur la machine (AnnonceTest). [recueLe] : SystemClock.elapsedRealtime à la réception.
 */
data class Annonce(
    val id: String,
    val titre: String,
    val texte: String,
    val heure: String,
    val voix: Boolean,
    val dureeMs: Long,
    val recueLe: Long,
) {
    /** Ligne affichée sur l'accueil. */
    val ligne: String get() = if (heure.isEmpty()) texte else "$heure  $texte"

    fun visible(maintenant: Long): Boolean = maintenant - recueLe < dureeMs

    companion object {
        /** Annonces gardées à l'écran : le lave-linge et le sèche-linge peuvent finir la même nuit. */
        const val MAX = 3
        /** L'assistant est occupé : nouvel essai toutes les [REESSAI_MS], abandon de la voix après [PATIENCE_MS]. */
        const val REESSAI_MS = 1_000L
        const val PATIENCE_MS = 120_000L
        private const val DUREE_MAX_S = 24 * 3600L

        /** Annonce du message du serveur, ou null sans identifiant ou sans texte. */
        fun lire(j: JSONObject, maintenant: Long): Annonce? {
            val id = j.optString("id")
            val texte = j.optString("texte").trim()
            if (id.isEmpty() || texte.isEmpty()) return null
            return Annonce(
                id, j.optString("titre").trim(), texte, j.optString("heure"), j.optBoolean("voix", false),
                j.optLong("duree_s", 3600L).coerceIn(60L, DUREE_MAX_S) * 1000L, maintenant,
            )
        }

        /**
         * [liste] avec [nouvelle] en tête, sans les annonces périmées. Null si elle y est déjà : au démarrage la
         * tablette ouvre parfois deux connexions, une annonce ne se dit qu'une fois.
         */
        fun ajouter(liste: List<Annonce>, nouvelle: Annonce, maintenant: Long): List<Annonce>? =
            if (liste.any { it.id == nouvelle.id }) null
            else (listOf(nouvelle) + liste.filter { it.visible(maintenant) }).take(MAX)

        /** Texte de l'accueil, la plus récente en haut, vide s'il n'y a rien à montrer. */
        fun affichage(liste: List<Annonce>, maintenant: Long): String =
            liste.filter { it.visible(maintenant) }.joinToString("\n") { it.ligne }
    }
}
