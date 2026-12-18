#ifndef FIELD_LIST_H
#define FIELD_LIST_H

// An ordered list of field structs, so a kernel can be written once for any
// number of fields: FIELDS::N, FIELDS::W (the widest) and FIELDS::at<I>.

template<int I, class F, class... Fs>
struct field_list_at {
    using type = typename field_list_at<I - 1, Fs...>::type;
};

template<class F, class... Fs>
struct field_list_at<0, F, Fs...> {
    using type = F;
};

template<class F, class... Fs>
struct field_list_max_w {
    static constexpr int REST = field_list_max_w<Fs...>::W;
    static constexpr int W = F::W > REST ? F::W : REST;
};

template<class F>
struct field_list_max_w<F> {
    static constexpr int W = F::W;
};

template<class... Fs>
struct field_list {
    static_assert(sizeof...(Fs) > 0, "field_list needs at least one field");
    static constexpr int N = sizeof...(Fs);
    static constexpr int W = field_list_max_w<Fs...>::W;

    template<int I>
    using at = typename field_list_at<I, Fs...>::type;
};

// The I-th field of a list, without the template keyword a dependent
// L::template at<I> needs, e.g. ac_int<field_at<_FIELDS, 0>::W, false>
template<class L, int I>
using field_at = typename L::template at<I>;

#endif // FIELD_LIST_H
