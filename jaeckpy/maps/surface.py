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
    Class that contains a surface z(x, y) fitted through measured points,
    e.g. a groundwater table or the top of a layer.

    A `Surface` is normally created with :func:`fit_surface`. It is called like a
    function: ``surface(x, y)`` returns z for scalars or arrays of any shape.

    :param method:      fitting method, "plane" or "rbf"
    :type method:       str
    :param points:      points table the surface was fitted to (columns x, y, z, ...)
    :type points:       pandas.DataFrame
    :param predict:     function (x, y) -> z
    :type predict:      Callable
    :param coef:        coefficients (a, b, c) of z = a*x + b*y + c, for a plane (default: None)
    :type coef:         tuple of float
    :param options:     fitting options, e.g. the RBFInterpolator arguments (default: None)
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
        Evaluate the surface.

        :param x:       easting(s)
        :type x:        float, numpy.ndarray
        :param y:       northing(s)
        :type y:        float, numpy.ndarray

        :return:        z at (x, y), same shape as the broadcast inputs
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
        Measured minus fitted z at the input points (all zero for an exact fit).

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
        Function to calculate the gradient dz/dx, dz/dy by central differences.

        :param x:       easting(s)
        :type x:        float, numpy.ndarray
        :param y:       northing(s)
        :type y:        float, numpy.ndarray
        :param h:       step in m (default: 0.5)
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
        Function to calculate the dip angle and dip direction, i.e. the direction in which
        the surface goes down. For a groundwater table this is the flow direction.

        :param x:           easting(s) (default: None, centroid of the points)
        :type x:            float, numpy.ndarray
        :param y:           northing(s) (default: None, centroid of the points)
        :type y:            float, numpy.ndarray
        :param z_is_depth:  whether z is a depth (positive downward) instead of an elevation (default: False)
        :type z_is_depth:   bool

        :return:            dip angle [deg], dip direction [deg clockwise from grid north]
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
        Function to describe the fit: residuals, plane equation, dip.

        :return:        multi-line description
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
    Function to fit a surface z(x, y) through measured points.

    - ``method="plane"``: least-squares plane z = a*x + b*y + c.
    - ``method="rbf"``: ``scipy.interpolate.RBFInterpolator``; all keyword arguments are passed
      through, e.g. ``kernel`` ("thin_plate_spline" (default), "linear", "cubic", "quintic",
      "gaussian", ...), ``degree`` (default 1: includes a plane trend), ``smoothing`` (default 0:
      exact fit; > 0 lets the surface miss the points) and ``epsilon`` (needed for e.g. "gaussian").

    Coordinates are centred on the mean before fitting, which keeps the fit numerically
    stable with large Swiss coordinates.

    :param points:      points table (output of :func:`prepare_points`); a raw table is
                        passed through :func:`prepare_points` first
    :type points:       pandas.DataFrame
    :param method:      "plane" or "rbf" (default: "plane")
    :type method:       str
    :param rbf_kwargs:  keyword arguments for scipy.interpolate.RBFInterpolator (method="rbf" only)
    :type rbf_kwargs:   Any

    :return:            fitted surface
    :rtype:             Surface

    :raises ValueError: for an unknown method
    :raises TypeError:  if keyword arguments are given with method="plane"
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
    Function to run a leave-one-out test: fit without each point in turn and predict it.
    The errors show how well a method predicts between points, which is the honest way to
    compare a plane with a spline when there are only a few points.

    :param points:      points table (output of :func:`prepare_points`)
    :type points:       pandas.DataFrame
    :param method:      "plane" or "rbf" (default: "plane")
    :type method:       str
    :param verbose:     whether to print the RMS error (default: True)
    :type verbose:      bool
    :param rbf_kwargs:  keyword arguments for scipy.interpolate.RBFInterpolator (method="rbf" only)
    :type rbf_kwargs:   Any

    :return:            table with label, z, predicted and error (predicted - z) per point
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
