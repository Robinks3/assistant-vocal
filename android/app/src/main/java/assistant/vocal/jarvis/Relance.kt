package assistant.vocal.jarvis

/**
 * Délai entre deux essais de connexion (0.55.0) : 1 s, 2 s, 4 s, 8 s, puis [maxMs] tant que le serveur ne répond pas.
 *
 * Après une coupure de courant, Home Assistant met une à plusieurs minutes à revenir. Réessayer toutes les 3 ou 5 s
 * pendant tout ce temps ne sert à rien, mais attendre longtemps retarde le retour : le plafond reste court (15 s), et
 * le retour du réseau ([SurveillanceReseau]) relance tout de suite sans attendre la fin du délai. Une connexion
 * réussie remet le compte à zéro. Sans Android, pour être testée sur la JVM.
 */
class Relance(private val minMs: Long = MIN_MS, private val maxMs: Long = MAX_MS) {

    private var echecs = 0

    /** Délai avant le prochain essai, qui double à chaque appel jusqu'au plafond. */
    @Synchronized
    fun prochainDelai(): Long {
        val delai = if (echecs >= 30) maxMs else minOf(maxMs, minMs shl echecs)
        if (echecs < 30) echecs++
        return delai
    }

    /** Connexion réussie, ou réseau revenu : le prochain essai repart du délai le plus court. */
    @Synchronized
    fun remettreAZero() {
        echecs = 0
    }

    /** Échecs de suite depuis la dernière connexion réussie. */
    val nombreEchecs: Int @Synchronized get() = echecs

    companion object {
        const val MIN_MS = 1_000L
        const val MAX_MS = 15_000L
    }
}
