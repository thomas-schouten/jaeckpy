"""
Flächen z(x, y) durch Messpunkte: Ausgleichsebene oder Spline (RBF), Kreuzvalidierung.
"""

# Standard libraries
import warnings
from typing import Any, Callable, Dict, Literal, Optional, Tuple, Union

# Third-party libraries
import numpy as _numpy
import pandas as _pandas
from scipy.interpolate import RBFInterpolator as _RBFInterpolator

# Local libraries
from .points import prepare_points

# Type aliases
ArrayLike = Union[float, _numpy.ndarray, _pandas.Series]
Method = Literal["plane", "rbf"]


class Surface:
    """
    Fläche z(x, y) durch Messpunkte, z.B. ein Grundwasserspiegel oder eine Schichtgrenze.

    Wird normalerweise mit :func:`fit_surface` erstellt und wie eine Funktion aufgerufen:
    ``surface(x, y)`` gibt die Kote, für einzelne Werte oder ganze Arrays.

    :param method:      Methode, "plane" oder "rbf"
    :type method:       str
    :param points:      verwendete Punkttabelle
    :type points:       pandas.DataFrame
    :param predict:     Funktion (x, y) -> z
    :type predict:      Callable
    :param coef:        (a, b, c) von z = a·x + b·y + c, nur bei der Ebene (Standard: None)
    :type coef:         tuple of float
    :param options:     verwendete Optionen, z.B. RBF-Argumente (Standard: None)
    :type options:      dict
    """
    def __init__(
            self,
            method: Method,
            points: _pandas.DataFrame,
            predict: Callable[[_numpy.ndarray, _numpy.ndarray], _numpy.ndarray],
            coef: Optional[Tuple[float, float, float]] = None,
            options: Optional[Dict[str, Any]] = None,
        ):
        self.method = method
        self.points = points
        self.coef = coef
        self.options = options or {}
        self._predict = predict

    def __call__(
            self,
            x: ArrayLike,
            y: ArrayLike,
        ) -> _numpy.ndarray:
        """
        Berechnet die Kote.

        :param x:       Ostwert(e)
        :type x:        float, numpy.ndarray
        :param y:       Nordwert(e)
        :type y:        float, numpy.ndarray

        :return:        Kote(n) in m ü.M.
        :rtype:         numpy.ndarray
        """
        return self._predict(_numpy.asarray(x, dtype=float), _numpy.asarray(y, dtype=float))

    def __repr__(self) -> str:
        return f"Surface(method={self.method!r}, points={len(self.points)}, options={self.options})"

    def __str__(self) -> str:
        return self.summary()

    @property
    def residuals(self) -> _numpy.ndarray:
        """
        Gemessene minus berechnete Kote an den Messpunkten (bei einem exakten Spline überall 0).

        :rtype:         numpy.ndarray
        """
        return self.points["z"].to_numpy() - self(self.points["x"].to_numpy(), self.points["y"].to_numpy())

    def gradient(
            self,
            x: ArrayLike,
            y: ArrayLike,
            h: float = 0.5,
        ) -> Tuple[_numpy.ndarray, _numpy.ndarray]:
        """
        Berechnet das Gefälle dz/dx, dz/dy (zentrale Differenzen).

        :param x:       Ostwert(e)
        :type x:        float, numpy.ndarray
        :param y:       Nordwert(e)
        :type y:        float, numpy.ndarray
        :param h:       Schrittweite in m (Standard: 0.5)
        :type h:        float

        :return:        dz/dx, dz/dy
        :rtype:         tuple of numpy.ndarray
        """
        x, y = _numpy.asarray(x, dtype=float), _numpy.asarray(y, dtype=float)
        dz_dx = (self(x + h, y) - self(x - h, y)) / (2 * h)
        dz_dy = (self(x, y + h) - self(x, y - h)) / (2 * h)

        return dz_dx, dz_dy

    def dip(
            self,
            x: Optional[ArrayLike] = None,
            y: Optional[ArrayLike] = None,
            z_is_depth: bool = False,
        ) -> Tuple[_numpy.ndarray, _numpy.ndarray]:
        """
        Berechnet Fallwinkel und Fallrichtung, d.h. die Richtung, in der die Fläche abfällt.
        Bei einem Grundwasserspiegel ist das die Fliessrichtung.

        :param x:           Ostwert(e) (Standard: Schwerpunkt der Messpunkte)
        :type x:            float, numpy.ndarray
        :param y:           Nordwert(e) (Standard: Schwerpunkt der Messpunkte)
        :type y:            float, numpy.ndarray
        :param z_is_depth:  z ist eine Tiefe (positiv nach unten) statt einer Kote (Standard: False)
        :type z_is_depth:   bool

        :return:            Fallwinkel [°], Fallrichtung [° ab Gitternord, im Uhrzeigersinn]
        :rtype:             tuple of numpy.ndarray
        """
        if x is None or y is None:
            x, y = self.points["x"].mean(), self.points["y"].mean()

        dz_dx, dz_dy = self.gradient(x, y)

        # Down-slope = -grad(elevation) = +grad(depth)
        sign = 1 if z_is_depth else -1
        dip_direction = _numpy.degrees(_numpy.arctan2(sign * dz_dx, sign * dz_dy)) % 360
        dip_angle = _numpy.degrees(_numpy.arctan(_numpy.hypot(dz_dx, dz_dy)))

        return dip_angle, dip_direction

    def summary(self) -> str:
        """
        Beschreibt die Fläche: Residuen, Gleichung der Ebene, Fallen.

        :return:        mehrzeiliger Text
        :rtype:         str
        """
        residuals = self.residuals
        lines = [
            f"Surface: {self.method}" + (f"  {self.options}" if self.options else ""),
            f"  points: {len(self.points)}, residuals: max |r| = {_numpy.abs(residuals).max():.3f}, "
            f"RMS = {_numpy.sqrt(_numpy.mean(residuals ** 2)):.3f}",
        ]
        if self.coef is not None:
            a, b, c = self.coef
            lines.append(f"  z = {a:.6f}*x + {b:.6f}*y + {c:.3f}")

        dip_angle, dip_direction = self.dip()
        where = "" if self.method == "plane" else " (at centroid)"
        lines.append(f"  dip {float(dip_angle):.2f}° towards {float(dip_direction):.1f}°{where}")

        return "\n".join(lines)


def fit_surface(
        points: _pandas.DataFrame,
        method: Method = "plane",
        **rbf_kwargs: Any,
    ) -> Surface:
    """
    Interpoliert eine Fläche z(x, y) durch Messpunkte.

    - ``method="plane"``: Ausgleichsebene z = a·x + b·y + c (kleinste Quadrate).
    - ``method="rbf"``: ``scipy.interpolate.RBFInterpolator``; alle weiteren Argumente werden
      weitergegeben, z.B. ``kernel`` ("thin_plate_spline" (Standard), "linear", "cubic", ...),
      ``degree`` (Standard 1: enthält einen Ebenen-Trend), ``smoothing`` (Standard 0: exakt
      durch die Punkte; > 0: darf die Punkte verfehlen) und ``epsilon`` (z.B. für "gaussian").

    Die Koordinaten werden intern auf den Schwerpunkt verschoben; das hält die Rechnung mit
    grossen LV95-Koordinaten stabil.

    :param points:      Punkttabelle (aus :func:`prepare_points`); eine andere Tabelle wird
                        zuerst mit :func:`prepare_points` umgewandelt
    :type points:       pandas.DataFrame
    :param method:      "plane" oder "rbf" (Standard: "plane")
    :type method:       str
    :param rbf_kwargs:  Argumente für scipy RBFInterpolator (nur "rbf")
    :type rbf_kwargs:   Any

    :return:            Fläche
    :rtype:             Surface

    :raises ValueError: bei unbekannter Methode
    :raises TypeError:  bei zusätzlichen Argumenten mit method="plane"
    """
    if not {"x", "y", "z"} <= set(points.columns):
        points = prepare_points(points)

    points = points.reset_index(drop=True)
    x, y, z = (points[k].to_numpy(dtype=float) for k in ("x", "y", "z"))
    x0, y0 = float(x.mean()), float(y.mean())

    if method == "plane":
        if rbf_kwargs:
            raise TypeError(f"method='plane' takes no extra arguments, got {list(rbf_kwargs)}.")

        A = _numpy.c_[x - x0, y - y0, _numpy.ones_like(x)]
        (a, b, c0), *_ = _numpy.linalg.lstsq(A, z, rcond=None)
        c = c0 - a * x0 - b * y0                      # intercept in absolute coordinates, for reporting

        def predict(X: _numpy.ndarray, Y: _numpy.ndarray) -> _numpy.ndarray:
            return a * (X - x0) + b * (Y - y0) + c0

        return Surface("plane", points, predict, coef=(float(a), float(b), float(c)))

    if method == "rbf":
        options = {"kernel": "thin_plate_spline", "degree": 1, **rbf_kwargs}
        rbf = _RBFInterpolator(_numpy.c_[x - x0, y - y0], z, **options)

        def predict(X: _numpy.ndarray, Y: _numpy.ndarray) -> _numpy.ndarray:
            X, Y = _numpy.broadcast_arrays(X, Y)
            xy = _numpy.c_[X.ravel() - x0, Y.ravel() - y0]
            return rbf(xy).reshape(X.shape)

        return Surface("rbf", points, predict, options=options)

    raise ValueError(f"Unknown method {method!r}; use 'plane' or 'rbf'.")


def cross_validate(
        points: _pandas.DataFrame,
        method: Method = "plane",
        verbose: bool = True,
        **rbf_kwargs: Any,
    ) -> _pandas.DataFrame:
    """
    Kreuzvalidierung (leave-one-out): jeder Punkt wird weggelassen, die Fläche ohne ihn
    berechnet und an seiner Stelle vorhergesagt. Der Fehler zeigt, wie gut eine Methode
    zwischen den Punkten schätzt, und ist bei wenigen Punkten der ehrliche Vergleich
    zwischen Ebene und Spline.

    :param points:      Punkttabelle
    :type points:       pandas.DataFrame
    :param method:      "plane" oder "rbf" (Standard: "plane")
    :type method:       str
    :param verbose:     RMS-Fehler ausgeben (Standard: True)
    :type verbose:      bool
    :param rbf_kwargs:  Argumente für scipy RBFInterpolator (nur "rbf")
    :type rbf_kwargs:   Any

    :return:            Tabelle mit label, z, predicted und error (predicted - z) pro Punkt
    :rtype:             pandas.DataFrame
    """
    if not {"x", "y", "z"} <= set(points.columns):
        points = prepare_points(points, verbose=False)
    points = points.reset_index(drop=True)

    xs, ys, zs = (points[k].to_numpy(dtype=float) for k in ("x", "y", "z"))

    rows = []
    for i in range(len(points)):
        try:
            surface = fit_surface(points.drop(index=i), method, **rbf_kwargs)
            predicted = float(surface(xs[i], ys[i]))
        except Exception as exc:                      # e.g. too few points for the kernel
            predicted = _numpy.nan
            warnings.warn(f"Leave-one-out fit without point {i} failed: {exc}")

        z_measured = float(zs[i])
        rows.append({
            "label": points.at[i, "label"] if "label" in points.columns else i,
            "z": z_measured,
            "predicted": predicted,
            "error": predicted - z_measured,
        })

    result = _pandas.DataFrame(rows)

    if verbose:
        rms = _numpy.sqrt(_numpy.nanmean(result["error"] ** 2))
        print(f"Leave-one-out [{method}{' ' + str(rbf_kwargs) if rbf_kwargs else ''}]: RMS error {rms:.3f}")

    return result
