package assistant.vocal.jarvis

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.view.View
import kotlin.math.roundToInt

/**
 * Anneaux des machines en cycle ou qui viennent de finir (0.59.0, maquette « L'anneau » choisie par le propriétaire).
 * L'arc vaut la part écoulée du cycle. Dans l'anneau, une machine vue de face : un tee-shirt dans le hublot pour
 * le sèche-linge, une goutte pour le lave-linge, une coche quand c'est fini. [compact] : les machines côte à côte sur
 * une ligne basse, quand la colonne porte déjà la santé ou la couche de service.
 */
internal class VueMachines(ctx: Context) : View(ctx) {

    var machines: List<Machine.Vue> = emptyList()
        set(v) {
            if (v == field) return
            val taille = v.size != field.size
            field = v
            contentDescription = v.joinToString(". ") { it.libelle }
            if (taille) requestLayout()
            invalidate()
        }
    var compact = false
        set(v) {
            if (v == field) return
            field = v
            requestLayout()
            invalidate()
        }
    var echelle = CadreMaquette.estimer(ctx)
        set(v) {
            if (v == field) return
            field = v
            requestLayout()
            invalidate()
        }

    private val trait = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND }
    private val mots = Paint(Paint.ANTI_ALIAS_FLAG).apply { typeface = Polices.texte(ctx) }
    private val gras = Paint(Paint.ANTI_ALIAS_FLAG).apply { typeface = Polices.texte(ctx, 500) }

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_YES
    }

    override fun onMeasure(largeurSpec: Int, hauteurSpec: Int) {
        val h = if (compact) COTE_COMPACT else COTE * machines.size + ECART * (machines.size - 1).coerceAtLeast(0)
        setMeasuredDimension((LARGEUR * echelle).roundToInt(), (h * echelle).roundToInt())
    }

    override fun hasOverlappingRendering(): Boolean = false

    override fun onDraw(c: Canvas) {
        c.save()
        c.scale(echelle, echelle)
        for (m in machines) {
            if (compact) {
                anneau(c, m, COTE_COMPACT)
                val x = COTE_COMPACT + 14f
                gras.textSize = 28f
                // « Bientôt fini » touche la machine voisine à 28 px : réduit juste ce qu'il faut.
                val place = LARGEUR / 2 - x - 12f
                val large = gras.measureText(m.valeur)
                if (large > place) gras.textSize = 28f * place / large
                gras.color = couleur(m)
                c.drawText(m.valeur, x, COTE_COMPACT / 2 + 10f, gras)
                c.translate(LARGEUR / 2, 0f)
            } else {
                anneau(c, m, COTE)
                val x = COTE + 24f
                // Sans détail, les deux lignes restantes se recentrent sur l'anneau.
                val y = if (m.detail.isEmpty()) 14f else 0f
                mots.textSize = 26f
                mots.color = Palette.texte2
                c.drawText(m.nom, x, 22f + y, mots)
                gras.textSize = 42f
                gras.color = couleur(m)
                c.drawText(m.valeur, x, 64f + y, gras)
                mots.textSize = 24f
                mots.color = Palette.texte3
                c.drawText(m.detail, x, 96f, mots)
                c.translate(0f, COTE + ECART)
            }
        }
        c.restore()
    }

    private fun couleur(m: Machine.Vue) = when (m.phase) {
        Machine.Phase.FINI -> Palette.soleil
        Machine.Phase.ERREUR -> Palette.accentLumiere
        else -> Palette.texte1
    }

    private fun anneau(c: Canvas, m: Machine.Vue, cote: Float) {
        c.save()
        c.scale(cote / 100f, cote / 100f)
        trait.strokeWidth = 6f
        trait.color = if (m.phase == Machine.Phase.ERREUR) Palette.accentLumiere else Palette.filet
        c.drawCircle(50f, 50f, 45f, trait)
        val part = m.part
        if (part != null && m.phase != Machine.Phase.FINI) {
            trait.color = if (m.phase == Machine.Phase.PAUSE) Palette.texte3 else Palette.soleil
            c.drawArc(5f, 5f, 95f, 95f, -90f, 360f * part.coerceIn(0f, 1f), false, trait)
        }
        if (m.phase == Machine.Phase.FINI) {
            trait.strokeWidth = 5f
            trait.color = Palette.soleil
            c.drawPath(COCHE, trait)
        } else {
            trait.color = Palette.texte2
            trait.strokeWidth = 3f
            c.drawPath(MACHINE, trait)
            trait.strokeWidth = 2.6f
            c.drawPath(if (m.genre == Machine.Genre.SECHAGE) TEE_SHIRT else GOUTTE, trait)
        }
        c.restore()
    }

    companion object {
        /** Pixels de maquette. */
        const val LARGEUR = 480f
        const val COTE = 104f
        const val COTE_COMPACT = 60f
        const val ECART = 24f

        // Dessins dans un carré de 100, anneau compris.
        private val COCHE = Path().apply { moveTo(33f, 51f); lineTo(45f, 63f); lineTo(68f, 38f) }
        private val MACHINE = Path().apply {
            addRoundRect(26f, 22f, 74f, 78f, 5f, 5f, Path.Direction.CW)
            moveTo(26f, 34f); lineTo(74f, 34f)
            moveTo(33f, 28f); lineTo(43f, 28f)
            addCircle(67f, 28f, 1f, Path.Direction.CW)
            addCircle(50f, 56f, 16f, Path.Direction.CW)
        }
        private val TEE_SHIRT = Path().apply {
            moveTo(45.4f, 48f); lineTo(39.4f, 51.4f); lineTo(42.2f, 56.8f); lineTo(44.8f, 55.6f); lineTo(44.8f, 64.8f)
            lineTo(55.2f, 64.8f); lineTo(55.2f, 55.6f); lineTo(57.8f, 56.8f); lineTo(60.6f, 51.4f); lineTo(54.6f, 48f)
            cubicTo(53.4f, 51f, 46.6f, 51f, 45.4f, 48f)
            close()
        }
        private val GOUTTE = Path().apply {
            moveTo(50f, 45.5f)
            cubicTo(54.6f, 52f, 57.6f, 55f, 57.6f, 59.4f)
            arcTo(42.4f, 51.8f, 57.6f, 67f, 0f, 180f, false)
            cubicTo(42.4f, 55f, 45.4f, 52f, 50f, 45.5f)
            close()
        }
    }
}
