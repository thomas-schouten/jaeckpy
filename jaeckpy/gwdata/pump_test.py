import numpy as np
import matplotlib.pyplot as plt


class PumpTestFitting:
    """
    Fits a logarithmic curve y = a * ln(x) + b through two data points.

    Typical use: relating pumping rate (x) to drawdown (y) in a pump test,
    or any two-point log-linear relationship.
    """

    def __init__(self, x1: float, y1: float, x2: float, y2: float):
        """
        Fit the curve through (x1, y1) and (x2, y2).

        Parameters
        ----------
        x1, y1 : coordinates of the first point  (x1 > 0)
        x2, y2 : coordinates of the second point (x2 > 0, x2 ≠ x1)
        """
        if x1 <= 0 or x2 <= 0:
            raise ValueError("x values must be positive for logarithmic fitting.")
        if x1 == x2:
            raise ValueError("x values must be distinct.")

        self.x1, self.y1 = x1, y1
        self.x2, self.y2 = x2, y2

        ln_x1, ln_x2 = np.log(x1), np.log(x2)
        self.a = (y2 - y1) / (ln_x2 - ln_x1)
        self.b = y1 - self.a * ln_x1

    # ------------------------------------------------------------------
    # Core methods
    # ------------------------------------------------------------------

    def evaluate(self, x: float | np.ndarray) -> float | np.ndarray:
        """Return y for a given x (or array of x values)."""
        x = np.asarray(x, dtype=float)
        if np.any(x <= 0):
            raise ValueError("x values must be positive.")
        return self.a * np.log(x) + self.b

    def inverse(self, y: float | np.ndarray) -> float | np.ndarray:
        """Return x for a given y (or array of y values)."""
        if self.a == 0:
            raise ValueError("Slope 'a' is zero — curve is flat, no unique x exists.")
        return np.exp((np.asarray(y, dtype=float) - self.b) / self.a)

    # ------------------------------------------------------------------
    # Display helpers
    # ------------------------------------------------------------------

    def __repr__(self) -> str:
        return (
            f"PumpTestFitting(a={self.a:.4f}, b={self.b:.4f})\n"
            f"  Curve : y = {self.a:.4f} * ln(x) + {self.b:.4f}\n"
            f"  Points: ({self.x1}, {self.y1}), ({self.x2}, {self.y2})"
        )

    def isohypse_table(self, isohypses: float | list[float]) -> dict[float, float]:
        """
        For each isohypse (y value), compute the distance from the pump (x).

        Prints a formatted table and returns a dict {isohypse: distance}.
        """
        isohypses = np.atleast_1d(isohypses)
        results = {}

        print(f"{'Isohypse':>12}  {'Distanz ab Pumpstelle':>22}")
        print("-" * 37)
        for y in isohypses:
            x = float(self.inverse(y))
            results[float(y)] = x
            print(f"{y:>12.3f}  {x:>19.2f} m")

        return results

    def plot(
        self,
        x_min: float | None = None,
        x_max: float | None = None,
        highlight_y: float | list[float] | None = None,
    ) -> None:
        """
        Plot the fitted curve.

        Parameters
        ----------
        x_min, x_max    : x range for the plot (defaults to a window around the input points)
        highlight_y     : one or more isohypse y values to mark on the plot (also prints table)
        """
        x_min = x_min or max(0.01, min(self.x1, self.x2) * 0.5)
        x_max = x_max or max(self.x1, self.x2) * 2.0

        x_plot = np.linspace(x_min, x_max, 400)
        y_plot = self.evaluate(x_plot)

        fig, ax = plt.subplots(figsize=(8, 5))
        ax.plot(x_plot, y_plot, label=f"y = {self.a:.3f}·ln(x) + {self.b:.3f}", zorder=2)
        ax.scatter([self.x1, self.x2], [self.y1, self.y2],
                   color="red", zorder=5, label="Input points")

        if highlight_y is not None:
            isohypses = np.atleast_1d(highlight_y)
            self.isohypse_table(isohypses)

            x_scat = [float(self.inverse(y)) for y in isohypses]
            y_scat = list(isohypses)

            for xval, yval in zip(x_scat, y_scat):
                ax.axhline(yval, color="green", linestyle="--", linewidth=0.8, alpha=0.4)
                ax.axvline(xval, color="green", linestyle="--", linewidth=0.8, alpha=0.4)

            ax.scatter(x_scat, y_scat, color="green", zorder=6,
                       label="Isohypsen", marker="x", s=100)

            # Annotate each point with its distance
            for xval, yval in zip(x_scat, y_scat):
                ax.annotate(f"{xval:.1f} m", xy=(xval, yval),
                            xytext=(6, 4), textcoords="offset points",
                            fontsize=8, color="green")

        ax.set_xlabel("Distanz ab Pumpstelle [m]")
        ax.set_ylabel("Isohypse [m ü.M.]")
        ax.set_title("Pump Test – Logarithmic Curve Fit")
        ax.legend()
        ax.grid(True)
        fig.tight_layout()
        plt.show()