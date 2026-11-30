"""
Pump tests: logarithmic fit through two points (e.g. drawdown vs. distance from the pump).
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
    Function to fit y = a * ln(x) + b through two points.

    :param x1:          x of the first point (> 0)
    :type x1:           float
    :param y1:          y of the first point
    :type y1:           float
    :param x2:          x of the second point (> 0, different from x1)
    :type x2:           float
    :param y2:          y of the second point
    :type y2:           float

    :return:            coefficients a, b
    :rtype:             tuple of float

    :raises ValueError: if an x value is not positive or both are equal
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
    Class that fits a logarithmic curve y = a * ln(x) + b through two data points.

    Typical use: relating the distance from the pump (x) to the groundwater level (y) in a
    pump test, or any other two-point log-linear relationship.

    :param x1:          x of the first point (> 0)
    :type x1:           float
    :param y1:          y of the first point
    :type y1:           float
    :param x2:          x of the second point (> 0, different from x1)
    :type x2:           float
    :param y2:          y of the second point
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
        Function to evaluate the curve.

        :param x:           x value(s), all > 0
        :type x:            float, numpy.ndarray

        :return:            y value(s)
        :rtype:             numpy.ndarray

        :raises ValueError: if an x value is not positive
        """
        x_arr = _numpy.asarray(x, dtype=float)
        if _numpy.any(x_arr <= 0):
            raise ValueError("x values must be positive.")
        return self.a * _numpy.log(x_arr) + self.b

    def inverse(self, y: ArrayLike) -> _numpy.ndarray:
        """
        Function to find the x value(s) for given y value(s).

        :param y:           y value(s)
        :type y:            float, numpy.ndarray

        :return:            x value(s)
        :rtype:             numpy.ndarray

        :raises ValueError: if the curve is flat (a = 0)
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
        Function to compute the distance from the pump for each isohypse (y value).

        :param isohypses:   isohypse(s) in m ü.M.
        :type isohypses:    float, list of float
        :param verbose:     whether to print the table (default: True)
        :type verbose:      bool

        :return:            {isohypse: distance}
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
        Function to plot the fitted curve, optionally with isohypses marked.

        :param x_min:       lower x limit (default: None, half the smaller input x)
        :type x_min:        float
        :param x_max:       upper x limit (default: None, twice the larger input x)
        :type x_max:        float
        :param highlight_y: isohypse(s) to mark; also prints the distance table (default: None)
        :type highlight_y:  float, list of float
        :param ax:          axes to plot on (default: None, a new figure)
        :type ax:           matplotlib.axes.Axes
        :param show:        whether to call plt.show() (default: True)
        :type show:         bool

        :return:            figure and axes
        :rtype:             tuple of (matplotlib.figure.Figure, matplotlib.axes.Axes)
        """
        x_min = x_min or max(0.01, min(self.x1, self.x2) * 0.5)
        x_max = x_max or max(self.x1, self.x2) * 2.0

        if ax is None:
            fig, ax = _plt.subplots(figsize=(8, 5))
        else:
            fig = ax.get_figure()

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
