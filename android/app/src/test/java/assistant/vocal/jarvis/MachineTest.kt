package assistant.vocal.jarvis

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneId

/** Machines de l'accueil (0.59.0) : ce qui est montré, et surtout quand rien ne l'est. */
class MachineTest {

    private val t = 1_797_170_000L
    private val utc = ZoneId.of("UTC")

    private fun machine(
        etat: String = "running", enCycle: Boolean = true, restant: Int? = 65, debut: Long = t - 6000, fin: Long = 0,
        ouverte: Boolean = false, porteLe: Long = 0,
    ) = Machine("Sèche-linge", Machine.Genre.SECHAGE, etat, enCycle, restant, debut, fin, ouverte, porteLe)

    private fun Machine.voir(effacee: Long = 0L) = vue(t, effacee, utc)

    @Test
    fun `en cycle, le temps restant, l'heure de fin et la part ecoulee`() {
        val v = machine().voir()!!
        assertEquals("1 h 05", v.valeur)
        assertEquals("fini vers ${Machine.heure(t + 3900, utc)}", v.detail)
        assertEquals(6000f / 9900f, v.part!!, 0.001f)
        assertEquals("45 min", machine(restant = 45).voir()!!.valeur)
    }

    @Test
    fun `a l'arret, rien, meme si la machine garde un temps restant`() {
        assertNull(machine(etat = "ready", enCycle = false, restant = 150).voir())
        assertNull(machine(etat = "unavailable", enCycle = false, restant = null).voir())
    }

    @Test
    fun `pause, erreur, cloud coupe et derniere minute`() {
        assertEquals(Machine.Phase.PAUSE, machine(etat = "pause").voir()!!.phase)
        assertEquals(Machine.Phase.ERREUR, machine(etat = "error").voir()!!.phase)
        val coupe = machine(etat = "unavailable", restant = null).voir()!!
        assertEquals("En cours", coupe.valeur)
        assertNull(coupe.part)
        assertEquals("Bientôt fini", machine(etat = "ready", restant = 150).voir()!!.valeur)
    }

    @Test
    fun `un cycle jamais termine finit par disparaitre`() {
        assertNull(machine(debut = t - Machine.CYCLE_MAX_S - 1).voir())
    }

    @Test
    fun `fini, jusqu'a une heure, la porte ou un toucher`() {
        val m = machine(etat = "ready", enCycle = false, fin = t - 720)
        assertEquals("il y a 12 min", m.voir()!!.detail)
        assertEquals(Machine.Phase.FINI, m.voir()!!.phase)
        assertNull(m.voir(effacee = t - 720))
        assertNotNull(m.voir(effacee = t - 90_000))
        assertNull(m.copy(porteOuverte = true).voir())
        assertNull(m.copy(porteLe = t - 60).voir())
        assertNotNull(m.copy(porteLe = t - 8000).voir())
        assertNull(m.copy(fin = t - Machine.FINI_S).voir())
        assertEquals("à l'instant", m.copy(fin = t + 5).voir()!!.detail)
    }

    private fun reglage(vararg plus: Pair<String, Any>) = JSONObject().put("nom", "Sèche-linge").put("genre", "sechage")
        .put("etat", "sensor.seche_linge_machine_status").put("restant", "sensor.seche_linge_temps_restant").put("cycle", "input_boolean.seche_linge_cycle_en_cours")
        .put("debut", "input_datetime.seche_linge_cycle_debut").put("fin", "input_datetime.seche_linge_cycle_fin").apply { plus.forEach { put(it.first, it.second) } }

    @Test
    fun `reglages incomplets ou reserves ignores`() {
        assertTrue(Machine.reglages(null, true).isEmpty())
        assertTrue(Machine.reglages(JSONArray().put(reglage("etat" to "sensor.a') }}")), true).isEmpty())
        assertTrue(Machine.reglages(JSONArray().put(reglage("genre" to "four")), true).isEmpty())
        val reserve = JSONArray().put(reglage("reserve" to true))
        assertEquals(1, Machine.reglages(reserve, true).size)
        assertTrue(Machine.reglages(reserve, false).isEmpty())
    }

    @Test
    fun `la configuration d'exemple est lue`() {
        assertEquals(2, Machine.reglages(ConfigMaison.json.optJSONArray("machines"), true).size)
        assertEquals(1, Machine.reglages(ConfigMaison.json.optJSONArray("machines"), false).size)
    }

    @Test
    fun `reponse de Home Assistant lue, valeurs absentes comprises`() {
        val r = Machine.reglages(JSONArray().put(reglage()), true)
        val lu = JSONArray("""[{"etat":"running","restant":"151","cycle":"on","debut":1797169469.0,"fin":0,"porte":"","porte_le":0}]""")
        val m = Machine.lire(r, lu).single()
        assertTrue(m.enCycle)
        assertEquals(151, m.restantMin)
        assertEquals(1_797_169_469L, m.debut)
        assertNull(Machine.lire(r, JSONArray("""[{"etat":"unavailable","restant":"unavailable","cycle":"on"}]""")).single().restantMin)
        assertTrue(Machine.lire(r, null).isEmpty())
    }

    @Test
    fun `l'annonce de fin n'est pas ecrite en double, les autres restent`() {
        fun annonce(titre: String) = Annonce(titre, titre, "Texte", "", true, 1000L, 0L)
        val liste = listOf(annonce("Sèche-linge terminé"), annonce("Sèche-linge en erreur"), annonce("Courrier"))
        fun restent(m: List<Machine>, effacees: Map<String, Long> = emptyMap()) = Machine.sansDoublon(liste, m, t, effacees).map { it.titre }
        val finie = machine(etat = "ready", enCycle = false, fin = t - 720)
        assertEquals(listOf("Sèche-linge en erreur", "Courrier"), restent(listOf(finie)))
        assertEquals(3, restent(emptyList()).size)
        // Finie la nuit, jamais vue : l'annonce revient quand l'anneau s'en va, sauf porte ouverte ou toucher.
        val vieille = finie.copy(fin = t - 5 * 3600)
        assertEquals(3, restent(listOf(vieille)).size)
        assertEquals(2, restent(listOf(vieille.copy(porteLe = t - 3600))).size)
        assertEquals(2, restent(listOf(vieille), mapOf("Sèche-linge" to vieille.fin)).size)
    }
}
