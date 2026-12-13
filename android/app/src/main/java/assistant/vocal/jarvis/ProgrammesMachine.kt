package assistant.vocal.jarvis

import org.json.JSONArray
import org.json.JSONObject

/**
 * Programmes d'une machine à choisir du doigt (0.60.0). Clé facultative `programmes` d'une machine de maison.json :
 * le script de Home Assistant qui démarre le cycle et la liste des programmes proposés. La fenêtre s'ouvre par une
 * commande du dictionnaire marquée `choisir_programme`. Logique pure, testée sur la machine (ProgrammesMachineTest).
 */
data class ProgrammesMachine(val machine: String, val script: String, val variables: Map<String, String>, val liste: List<Programme>) {

    /** [nom] : le linge, dit simplement. [detail] : le programme de la machine, facultatif. [code] : ce que reçoit le script. */
    data class Programme(val nom: String, val detail: String, val code: String)

    /** Corps de `script.turn_on` : les variables de la machine, plus `programme`. */
    fun corps(p: Programme): JSONObject = JSONObject().put("entity_id", script)
        .put("variables", JSONObject(variables).put("programme", p.code))

    /** Ce que la sécurité vérifie avant l'envoi. */
    fun verification(p: Programme): JSONObject = corps(p).put("service", SERVICE)

    companion object {
        const val SERVICE = "script.turn_on"
        const val MAX = 30
        private val SCRIPT = Regex("""^script\.[a-z0-9_]+$""")

        /** Programmes de la machine [nom], ou null : machine absente, réservée au propriétaire, ou liste mal écrite. */
        fun lire(machines: JSONArray?, nom: String, proprietaire: Boolean): ProgrammesMachine? {
            val m = (0 until (machines?.length() ?: 0)).mapNotNull { machines!!.optJSONObject(it) }
                .firstOrNull { it.optString("nom").trim().equals(nom.trim(), ignoreCase = true) } ?: return null
            if (Securite.protege(nom) || (m.optBoolean("reserve", false) && !proprietaire)) return null
            val o = m.optJSONObject("programmes") ?: return null
            val script = o.optString("script").takeIf { SCRIPT.matches(it) && !Securite.protege(it) } ?: return null
            val v = o.optJSONObject("variables")
            val variables = v?.keys()?.asSequence()?.associateWith { v.optString(it) } ?: emptyMap()
            val l = o.optJSONArray("liste")
            val liste = (0 until (l?.length() ?: 0)).mapNotNull { i ->
                val p = l!!.optJSONObject(i) ?: return@mapNotNull null
                Programme(p.optString("nom").trim(), p.optString("detail").trim(), p.optString("code").trim())
                    .takeIf { it.nom.isNotEmpty() && it.code.isNotEmpty() }
            }.take(MAX)
            return if (liste.isEmpty()) null else ProgrammesMachine(m.optString("nom").trim(), script, variables, liste)
        }
    }
}
