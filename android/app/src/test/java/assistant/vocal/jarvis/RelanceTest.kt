package assistant.vocal.jarvis

import org.junit.Assert.assertEquals
import org.junit.Test

/** Délai croissant entre deux essais de connexion (0.55.0). */
class RelanceTest {

    @Test
    fun delaiDoubleJusquAuPlafond() {
        val r = Relance(1_000, 15_000)
        assertEquals(listOf(1_000L, 2_000L, 4_000L, 8_000L, 15_000L, 15_000L), List(6) { r.prochainDelai() })
    }

    @Test
    fun connexionReussieRemetAZero() {
        val r = Relance(1_000, 15_000)
        repeat(5) { r.prochainDelai() }
        assertEquals(5, r.nombreEchecs)
        r.remettreAZero()
        assertEquals(0, r.nombreEchecs)
        assertEquals(1_000L, r.prochainDelai())
    }

    @Test
    fun longueCoupureResteAuPlafond() {
        // Une nuit sans Home Assistant : des milliers d'essais, jamais de débordement ni de délai négatif.
        val r = Relance(1_000, 15_000)
        repeat(10_000) { r.prochainDelai() }
        assertEquals(15_000L, r.prochainDelai())
    }

    @Test
    fun reglagesParDefaut() {
        val r = Relance()
        assertEquals(Relance.MIN_MS, r.prochainDelai())
        repeat(10) { r.prochainDelai() }
        assertEquals(Relance.MAX_MS, r.prochainDelai())
    }
}
