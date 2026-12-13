package assistant.vocal.jarvis

import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.ZoneId

/**
 * Machine suivie sur l'accueil (0.59.0) : lave-linge, sèche-linge, montrée seulement pendant un cycle et une heure
 * après sa fin. Section `machines` de maison.json, une entrée par machine. Logique pure, testée sur la machine
 * (MachineTest). Les instants viennent de Home Assistant ([debut] et [fin], des input_datetime écrits par les
 * automatisations) : l'avancement reste juste après un redémarrage de l'appli.
 */
data class Machine(
    val nom: String,
    val genre: Genre,
    /** État dit par la machine : running, pause, error, ready, unavailable... */
    val etat: String,
    val enCycle: Boolean,
    /** Temps restant en minutes, ou null s'il est illisible. */
    val restantMin: Int?,
    /** Instants en secondes depuis 1970, 0 si inconnus. */
    val debut: Long,
    val fin: Long,
    val porteOuverte: Boolean,
    val porteLe: Long,
) {
    enum class Genre { SECHAGE, LAVAGE }
    enum class Phase { EN_COURS, PAUSE, ERREUR, FINI }

    /** Ce que montre l'accueil. [part] : avancement de 0 à 1, null s'il est inconnu. */
    data class Vue(val nom: String, val genre: Genre, val phase: Phase, val valeur: String, val detail: String, val part: Float?) {
        val libelle: String get() = listOf(nom, valeur, detail).filter { it.isNotEmpty() }.joinToString(", ")
    }

    /** Entités d'une machine dans la configuration. [porte] est facultative, [reserve] la garde aux appareils du propriétaire. */
    data class Reglage(
        val nom: String, val genre: Genre, val etat: String, val restant: String, val cycle: String,
        val debut: String, val fin: String, val porte: String, val reserve: Boolean,
    )

    /** Rien à montrer : null. [effacee] : fin du cycle que le propriétaire a effacée d'un toucher. */
    fun vue(maintenant: Long, effacee: Long, fuseau: ZoneId): Vue? {
        if (enCycle) {
            if (debut > 0 && maintenant - debut > CYCLE_MAX_S) return null
            if (etat == "error") return Vue(nom, genre, Phase.ERREUR, "En erreur", "à vérifier", null)
            val reste = restantMin?.takeIf { it > 0 && etat !in FINISSANTS }
            val part = if (reste == null || debut <= 0) null else {
                val passe = (maintenant - debut).coerceAtLeast(0)
                passe.toFloat() / (passe + reste * 60L)
            }
            if (etat == "pause") return Vue(nom, genre, Phase.PAUSE, "En pause", reste?.let { "encore ${duree(it)}" } ?: "", part)
            return when {
                reste != null -> Vue(nom, genre, Phase.EN_COURS, duree(reste), "fini vers ${heure(maintenant + reste * 60L, fuseau)}", part)
                etat in FINISSANTS -> Vue(nom, genre, Phase.EN_COURS, "Bientôt fini", "", 1f)
                else -> Vue(nom, genre, Phase.EN_COURS, "En cours", "", null)
            }
        }
        val age = maintenant - fin
        if (fin <= 0 || age < -60 || age >= FINI_S || vuParQuelquun(effacee)) return null
        val min = (age.coerceAtLeast(0) / 60).toInt()
        return Vue(nom, genre, Phase.FINI, "Terminé", if (min == 0) "à l'instant" else "il y a $min min", 1f)
    }

    /** La fin du cycle est connue de quelqu'un : effacée d'un toucher, ou porte ouverte depuis. */
    private fun vuParQuelquun(effacee: Long): Boolean = fin == effacee || porteOuverte || porteLe > fin

    companion object {
        const val FINI_S = 3600L
        /** Un cycle « en cours » depuis si longtemps est une fin ratée : il n'est plus montré. */
        const val CYCLE_MAX_S = 12 * 3600L
        private val FINISSANTS = setOf("ready", "ending")
        private val ENTITE = Regex("""^[a-z_]+\.[a-z0-9_]+$""")

        fun duree(min: Int): String = if (min < 60) "$min min" else "%d h %02d".format(min / 60, min % 60)

        fun heure(s: Long, fuseau: ZoneId): String = Instant.ofEpochSecond(s).atZone(fuseau).let { "%d h %02d".format(it.hour, it.minute) }

        /** Machines de la configuration. Une entrée incomplète ou mal écrite est ignorée. */
        fun reglages(liste: JSONArray?, proprietaire: Boolean): List<Reglage> = (0 until (liste?.length() ?: 0)).mapNotNull { i ->
            val o = liste!!.optJSONObject(i) ?: return@mapNotNull null
            fun entite(cle: String) = o.optString(cle).takeIf { ENTITE.matches(it) && !Securite.protege(it) } ?: ""
            val genre = when (o.optString("genre")) { "sechage" -> Genre.SECHAGE; "lavage" -> Genre.LAVAGE; else -> return@mapNotNull null }
            Reglage(
                o.optString("nom").trim(), genre, entite("etat"), entite("restant"), entite("cycle"), entite("debut"), entite("fin"),
                entite("porte"), o.optBoolean("reserve", false),
            ).takeIf { r -> listOf(r.nom, r.etat, r.restant, r.cycle, r.debut, r.fin).none { it.isEmpty() } && !Securite.protege(r.nom) && (proprietaire || !r.reserve) }
        }.take(MAX)

        const val MAX = 2

        /** Morceau du modèle de Maison.lireMaison : une liste JSON, dans l'ordre de [r]. */
        fun modele(r: List<Reglage>): String = r.joinToString(", ", "[", "]") { m ->
            val porte = if (m.porte.isEmpty()) "'porte': '', 'porte_le': 0"
            else "'porte': states('${m.porte}'), 'porte_le': as_timestamp(states.${m.porte}.last_changed, 0)"
            "{'etat': states('${m.etat}'), 'restant': states('${m.restant}'), 'cycle': states('${m.cycle}'), " +
                "'debut': state_attr('${m.debut}', 'timestamp') or 0, 'fin': state_attr('${m.fin}', 'timestamp') or 0, $porte}"
        }

        fun lire(r: List<Reglage>, lu: JSONArray?): List<Machine> = r.mapIndexedNotNull { i, m ->
            val o = lu?.optJSONObject(i) ?: return@mapIndexedNotNull null
            Machine(
                m.nom, m.genre, o.optString("etat"), o.optString("cycle") == "on", o.optString("restant").toDoubleOrNull()?.toInt(),
                o.optDouble("debut", 0.0).toLong(), o.optDouble("fin", 0.0).toLong(), o.optString("porte") == "on",
                o.optDouble("porte_le", 0.0).toLong(),
            )
        }

        /**
         * Annonces sans celles de fin de cycle (« Sèche-linge terminé ») que l'anneau dit déjà ou que quelqu'un a vues.
         * Une fin de nuit que personne n'a vue garde donc son annonce quand l'anneau s'en va, une heure après.
         */
        fun sansDoublon(annonces: List<Annonce>, machines: List<Machine>, maintenant: Long, effacees: Map<String, Long>): List<Annonce> {
            val titres = machines.filter { !it.enCycle && it.fin > 0 && (maintenant - it.fin < FINI_S || it.vuParQuelquun(effacees[it.nom] ?: 0L)) }
                .map { "${it.nom} terminé".lowercase() }
            return annonces.filter { it.titre.lowercase() !in titres }
        }
    }
}
