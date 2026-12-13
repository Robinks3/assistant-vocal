package assistant.vocal.jarvis

import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

/** Fenêtre des programmes d'une machine (0.60.0) : lecture de la configuration et commande envoyée. */
class ProgrammesMachineTest {

    private fun machines(programmes: String, reserve: Boolean = false) =
        JSONArray("""[{"nom": "Sèche-linge", "reserve": $reserve, "programmes": $programmes}]""")

    private val bon = """{"script": "script.lancer_programme", "variables": {"machine": "seche_linge"},
        "liste": [{"nom": "Draps", "detail": "Linge de lit", "code": "draps"}, {"nom": "", "code": "x"}, {"nom": "Sans code"}]}"""

    @Test
    fun `la commande porte la machine et le programme touche`() {
        val p = ProgrammesMachine.lire(machines(bon), "sèche-linge", false)!!
        assertEquals(listOf("Draps"), p.liste.map { it.nom })
        val c = p.corps(p.liste[0])
        assertEquals("script.lancer_programme", c.getString("entity_id"))
        assertEquals("seche_linge", c.getJSONObject("variables").getString("machine"))
        assertEquals("draps", c.getJSONObject("variables").getString("programme"))
        assertEquals("script.turn_on", p.verification(p.liste[0]).getString("service"))
    }

    @Test
    fun `rien sans script valable, sans programme ou pour une autre machine`() {
        assertNull(ProgrammesMachine.lire(machines(bon), "Lave-linge", true))
        assertNull(ProgrammesMachine.lire(machines(bon.replace("script.lancer_programme", "switch.prise")), "Sèche-linge", true))
        assertNull(ProgrammesMachine.lire(machines("""{"script": "script.x", "liste": []}"""), "Sèche-linge", true))
        assertNull(ProgrammesMachine.lire(null, "Sèche-linge", true))
    }

    @Test
    fun `une machine reservee n'ouvre que chez le proprietaire`() {
        assertNull(ProgrammesMachine.lire(machines(bon, reserve = true), "Sèche-linge", false))
        assertNotNull(ProgrammesMachine.lire(machines(bon, reserve = true), "Sèche-linge", true))
    }

    @Test
    fun `la configuration chargee ouvre ses programmes`() {
        val d = ConfigMaison.json.optJSONArray("machines") ?: return
        val avec = (0 until d.length()).map { d.getJSONObject(it) }.filter { it.has("programmes") }
        for (m in avec) assertNotNull(m.getString("nom"), ProgrammesMachine.lire(d, m.getString("nom"), true))
    }
}
