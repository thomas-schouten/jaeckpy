"""
Pumpversuche: logarithmische Kurve durch zwei Punkte (z.B. Wasserspiegel gegen Distanz zur Pumpstelle).
"""

# Standard libraries
from typing import Dict, List, Optional, Sequence, Tuple, Union

# Third-party libraries
import numpy as _numpy
import matplotlib.pyplot as _plt
from matplotlib.axes import Axes
from matplotlib.figure import Figure

# Type aliases
ArrayLike = Union[float, Sequence[float], _numpy.ndarray]


def log_curve_through_two_points(
        x1: float,
        y1: float,
        x2: float,
        y2: float,
    ) -> Tuple[float, float]:
    """
    Legt die Kurve y = a · ln(x) + b durch zwei Punkte.

    :param x1:          x des ersten Punkts (> 0)
    :type x1:           float
    :param y1:          y des ersten Punkts
    :type y1:           float
    :param x2:          x des zweiten Punkts (> 0, verschieden von x1)
    :type x2:           float
    :param y2:          y des zweiten Punkts
    :type y2:           float

    :return:            Koeffizienten a, b
    :rtype:             tuple of float

    :raises ValueError: wenn ein x nicht positiv ist oder beide gleich sind
    """
    if x1 <= 0 or x2 <= 0:
        raise ValueError("x values must be positive for logarithmic fitting.")
    if x1 == x2:
        raise ValueError("x values must be distinct.")

    ln_x1, ln_x2 = _numpy.log(x1), _numpy.log(x2)
    a = (y2 - y1) / (ln_x2 - ln_x1)
    b = y1 - a * ln_x1

    return float(a), float(b)


class PumpTestFitting:
    """
    Logarithmische Kurve y = a · ln(x) + b durch zwei Messpunkte.

    Typische Anwendung: Grundwasserspiegel (y) in Abhängigkeit der Distanz zur
    Pumpstelle (x) bei einem Pumpversuch.

    :param x1:          x des ersten Punkts (> 0)
    :type x1:           float
    :param y1:          y des ersten Punkts
    :type y1:           float
    :param x2:          x des zweiten Punkts (> 0, verschieden von x1)
    :type x2:           float
    :param y2:          y des zweiten Punkts
    :type y2:           float
    """
    def __init__(
            self,
            x1: float,
            y1: float,
            x2: float,
            y2: float,
        ):
        self.x1, self.y1 = x1, y1
        self.x2, self.y2 = x2, y2
        self.a, self.b = log_curve_through_two_points(x1, y1, x2, y2)

    def __repr__(self) -> str:
        return (
            f"PumpTestFitting(a={self.a:.4f}, b={self.b:.4f})\n"
            f"  Curve : y = {self.a:.4f} * ln(x) + {self.b:.4f}\n"
            f"  Points: ({self.x1}, {self.y1}), ({self.x2}, {self.y2})"
        )

    def evaluate(self, x: ArrayLike) -> _numpy.ndarray:
        """
        Berechnet y für gegebene x.

        :param x:           x-Wert(e), alle > 0
        :type x:            float, numpy.ndarray

        :return:            y-Wert(e)
        :rtype:             numpy.ndarray

        :raises ValueError: wenn ein x nicht positiv ist
        """
        x_arr = _numpy.asarray(x, dtype=float)
        if _numpy.any(x_arr <= 0):
            raise ValueError("x values must be positive.")
        return self.a * _numpy.log(x_arr) + self.b

    def inverse(self, y: ArrayLike) -> _numpy.ndarray:
        """
        Berechnet x für gegebene y (z.B. die Distanz, in der eine Isohypse liegt).

        :param y:           y-Wert(e)
        :type y:            float, numpy.ndarray

        :return:            x-Wert(e)
        :rtype:             numpy.ndarray

        :raises ValueError: wenn die Kurve flach ist (a = 0)
        """
        if self.a == 0:
            raise ValueError("Slope 'a' is zero — curve is flat, no unique x exists.")
        return _numpy.exp((_numpy.asarray(y, dtype=float) - self.b) / self.a)

    def isohypse_table(
            self,
            isohypses: ArrayLike,
            verbose: bool = True,
        ) -> Dict[float, float]:
        """
        Berechnet für jede Isohypse die Distanz zur Pumpstelle.

        :param isohypses:   Isohypse(n) in m ü.M.
        :type isohypses:    float, list of float
        :param verbose:     Tabelle ausgeben (Standard: True)
        :type verbose:      bool

        :return:            {Isohypse: Distanz}
        :rtype:             dict
        """
        results: Dict[float, float] = {}
        if verbose:
            print(f"{'Isohypse':>12}  {'Distanz ab Pumpstelle':>22}")
            print("-" * 37)
        for y in _numpy.atleast_1d(_numpy.asarray(isohypses, dtype=float)):
            x = float(self.inverse(y))
            results[float(y)] = x
            if verbose:
                print(f"{y:>12.3f}  {x:>19.2f} m")

        return results

    def plot(
            self,
            x_min: Optional[float] = None,
            x_max: Optional[float] = None,
            highlight_y: Optional[ArrayLike] = None,
            ax: Optional[Axes] = None,
            show: bool = True,
        ) -> Tuple[Figure, Axes]:
        """
        Zeichnet die Kurve, optional mit markierten Isohypsen.

        :param x_min:       untere x-Grenze (Standard: halbes kleineres x der Messpunkte)
        :type x_min:        float
        :param x_max:       obere x-Grenze (Standard: doppeltes grösseres x)
        :type x_max:        float
        :param highlight_y: zu markierende Isohypse(n); gibt auch die Distanztabelle aus (Standard: None)
        :type highlight_y:  float, list of float
        :param ax:          Achse zum Zeichnen (Standard: None, neue Figur)
        :type ax:           matplotlib.axes.Axes
        :param show:        plt.show() aufrufen (Standard: True)
        :type show:         bool

        :return:            Figur und Achse
        :rtype:             tuple of (matplotlib.figure.Figure, matplotlib.axes.Axes)
        """
        x_min = x_min or max(0.01, min(self.x1, self.x2) * 0.5)
        x_max = x_max or max(self.x1, self.x2) * 2.0

        if ax is None:
            fig, ax = _plt.subplots(figsize=(8, 5))
        else:
            fig = ax.get_figure()  # type: ignore[assignment]

        x_plot = _numpy.linspace(x_min, x_max, 400)
        ax.plot(x_plot, self.evaluate(x_plot), label=f"y = {self.a:.3f}·ln(x) + {self.b:.3f}", zorder=2)
        ax.scatter([self.x1, self.x2], [self.y1, self.y2], color="red", zorder=5, label="Input points")

        if highlight_y is not None:
            isohypses: List[float] = [float(v) for v in _numpy.atleast_1d(_numpy.asarray(highlight_y, dtype=float))]
            self.isohypse_table(isohypses)
            distances = [float(self.inverse(y)) for y in isohypses]

            for x_val, y_val in zip(distances, isohypses):
                ax.axhline(y_val, color="green", linestyle="--", linewidth=0.8, alpha=0.4)
                ax.axvline(x_val, color="green", linestyle="--", linewidth=0.8, alpha=0.4)
                ax.annotate(f"{x_val:.1f} m", xy=(x_val, y_val), xytext=(6, 4),
                            textcoords="offset points", fontsize=8, color="green")
            ax.scatter(distances, isohypses, color="green", zorder=6, label="Isohypsen", marker="x", s=100)

        ax.set_xlabel("Distanz ab Pumpstelle [m]")
        ax.set_ylabel("Isohypse [m ü.M.]")
        ax.set_title("Pump Test – Logarithmic Curve Fit")
        ax.legend()
        ax.grid(True)
        fig.tight_layout()

        if show:
            _plt.show()

        return fig, ax  # type: ignore[return-value]
