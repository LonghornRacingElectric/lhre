using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace Lhre.Beam
{
    /// <summary>"The computer is yours", the names and the search (card.xaml).</summary>
    sealed class NameCard
    {
        const int MostFound = 6, RowHeight = 44;
        static readonly Brush Chosen = new SolidColorBrush(Color.FromRgb(0xDD, 0xEB, 0xF1));

        public readonly FrameworkElement Root = Look.Layout("card.xaml");
        readonly Beam beam;
        readonly Action activate;
        readonly TextBlock title, text;
        readonly FrameworkElement time, names, search, foot;
        readonly Border part;
        readonly Panel people, found;
        readonly TextBox box;
        readonly Button bumped, back, keep;
        View view;
        bool searching;
        int chosen;
        string shown;

        /// <summary>`activate` gives the keyboard to the card. Only a click of the person may do that.</summary>
        public NameCard(Beam beam, Action activate, Action openBoard, bool hasBoard)
        {
            this.beam = beam;
            this.activate = activate;
            title = Look.Part<TextBlock>(Root, "Title");
            text = Look.Part<TextBlock>(Root, "Text");
            time = Look.Part<FrameworkElement>(Root, "Time");
            part = Look.Part<Border>(Root, "Part");
            names = Look.Part<FrameworkElement>(Root, "Names");
            search = Look.Part<FrameworkElement>(Root, "Search");
            foot = Look.Part<FrameworkElement>(Root, "Foot");
            people = Look.Part<Panel>(Root, "People");
            found = Look.Part<Panel>(Root, "Found");
            box = Look.Part<TextBox>(Root, "Box");
            bumped = Look.Part<Button>(Root, "Bumped");
            back = Look.Part<Button>(Root, "Back");
            keep = Look.Part<Button>(Root, "Keep");
            // The same height for each number of names, so that the card does not jump while somebody types.
            found.MinHeight = (MostFound + 1) * RowHeight;
            var board = Look.Part<Button>(Root, "Board");
            Look.Visible(board, hasBoard);
            board.Click += delegate { openBoard(); };
            bumped.Click += delegate { beam.Bumped(); };
            back.Click += delegate { Search(false); };
            keep.Click += delegate { beam.KeepFree(); };
            box.TextChanged += delegate { Find(); };
            Root.MouseMove += delegate { beam.CardUsed(); };
            Root.PreviewKeyDown += OnKey;
            Root.PreviewTextInput += OnText;
        }

        /// <summary>The card comes back with the names, and not with what somebody typed before.</summary>
        public void Reset()
        {
            searching = false;
            box.Text = "";
        }

        public void Show(View now)
        {
            view = now;
            bool hold = view.Mode == Mode.Hold, kept = view.KeptUntil != null;
            string until = kept ? Words.Time(view.KeptUntil.Value, view.Now, view.Zone) : null;
            if (view.Thanks)
            {
                title.Text = "It is yours, " + view.Person;
                text.Text = (kept ? "No team jobs before " + until + ". If you leave earlier" : "No team jobs run while you use it. When you leave") + ", click “I’m done” at the bottom right.";
            }
            else if (hold)
            {
                title.Text = "The computer is yours";
                text.Text = "Our jobs are paused. They stop when you pick your name, or if you are still here in " + Words.Countdown(view.Left) + ".";
            }
            else if (kept)
            {
                title.Text = "It stays free";
                text.Text = "No team jobs before " + until + ".";
            }
            else
            {
                title.Text = "Claim this computer";
                text.Text = view.Person == null ? "Nobody has claimed it yet." : view.Person + " has claimed it.";
            }
            Look.Visible(time, hold && !view.Thanks);
            part.Width = Math.Max(0, Math.Min(1, view.LeftPart)) * 576;
            Look.Visible(names, !view.Thanks && !searching);
            Look.Visible(search, !view.Thanks && searching);
            Look.Visible(foot, !view.Thanks);
            Look.Visible(bumped, hold && !searching);
            Look.Visible(back, searching);
            Look.Visible(keep, !kept && !searching);
            ShowNames();
        }

        void ShowNames()
        {
            string key = string.Join("\n", view.Recents);
            if (key == shown) return;
            shown = key;
            people.Children.Clear();
            foreach (string name in view.Recents)
            {
                string person = name;
                AddButton(name, delegate { beam.PickName(person); });
            }
            AddButton(view.Recents.Count == 0 ? "Find your name" : "Someone else", delegate { Search(true); });
        }

        void AddButton(string label, RoutedEventHandler click)
        {
            var button = new Button { Content = label, Margin = new Thickness(0, 0, 10, 10), MaxWidth = 566 };
            button.SetResourceReference(FrameworkElement.StyleProperty, "Button");
            button.Click += click;
            people.Children.Add(button);
        }

        void Search(bool yes)
        {
            searching = yes;
            beam.CardUsed();
            Show(view);
            if (!yes) return;
            Find();
            activate();
            box.Focus();
        }

        /// <summary>Fills the list with the names that fit, and with what the person typed as the last choice.</summary>
        void Find()
        {
            found.Children.Clear();
            if (!searching) return;
            beam.CardUsed();
            string typed = Words.Clean(box.Text, 60);
            // Without a letter, it chooses nobody, so that Enter does not claim the computer for another person.
            // And it leaves out the names that were on the card before, because the person just said no to them.
            chosen = typed == "" ? -1 : 0;
            List<string> fitting = Words.Find(typed == "" ? view.People.Except(view.Recents) : view.Recents.Concat(view.People), typed, MostFound);
            foreach (string name in fitting) AddRow(name, name);
            if (typed != "" && !fitting.Any(n => string.Equals(n, typed, StringComparison.CurrentCultureIgnoreCase)))
                AddRow("Use “" + typed + "”", typed);
            Mark();
        }

        void AddRow(string label, string name)
        {
            var words = new TextBlock
            {
                Text = label, FontSize = 22, Foreground = (Brush)Application.Current.Resources["Ink"], TextWrapping = TextWrapping.NoWrap,
                TextTrimming = TextTrimming.CharacterEllipsis, LineStackingStrategy = LineStackingStrategy.MaxHeight, VerticalAlignment = VerticalAlignment.Center
            };
            words.SetResourceReference(TextBlock.FontFamilyProperty, "Body");
            var row = new Border
            {
                Height = RowHeight, CornerRadius = new CornerRadius(6), Padding = new Thickness(14, 0, 14, 0), Cursor = Cursors.Hand, Tag = name, Child = words
            };
            row.MouseMove += delegate { chosen = found.Children.IndexOf(row); Mark(); };
            row.MouseLeftButtonUp += delegate { beam.PickName(name); };
            found.Children.Add(row);
        }

        void Mark()
        {
            for (int i = 0; i < found.Children.Count; i++)
                ((Border)found.Children[i]).Background = i == chosen ? Chosen : Brushes.Transparent;
        }

        void OnKey(object sender, KeyEventArgs key)
        {
            beam.CardUsed();
            if (key.Key == Key.Escape && !searching) beam.CloseCard();
            else if (key.Key == Key.Escape) Search(false);
            else if (!searching || found.Children.Count == 0) return;
            else if (key.Key == Key.Down) chosen = Math.Min(chosen + 1, found.Children.Count - 1);
            else if (key.Key == Key.Up) chosen = Math.Max(chosen - 1, 0);
            else if (key.Key == Key.Enter && key.OriginalSource == box && chosen >= 0) beam.PickName((string)((Border)found.Children[chosen]).Tag);
            else return;
            Mark();
            key.Handled = true;
        }

        void OnText(object sender, TextCompositionEventArgs typed)
        {
            // Who starts to type on the names wants the search.
            if (searching || typed.Text.Trim() == "" || char.IsControl(typed.Text[0])) return;
            box.Text = typed.Text;
            Search(true);
            box.CaretIndex = box.Text.Length;
            typed.Handled = true;
        }
    }

    /// <summary>"Are you still using this computer?" (question.xaml).</summary>
    sealed class Question
    {
        public readonly FrameworkElement Root = Look.Layout("question.xaml");
        readonly TextBlock title, text, count;

        public Question(Beam beam)
        {
            title = Look.Part<TextBlock>(Root, "Title");
            text = Look.Part<TextBlock>(Root, "Text");
            count = Look.Part<TextBlock>(Root, "Count");
            Look.Part<Button>(Root, "Still").Click += delegate { beam.StillHere(); };
            Look.Part<Button>(Root, "Done").Click += delegate { beam.Done(); };
            Root.MouseMove += delegate { beam.QuestionUsed(); };
        }

        public void Show(View view)
        {
            // Each mouse move is an answer already. The question stays a moment with its buttons in the same
            // place, because nobody could click "I'm done" without moving the mouse.
            title.Text = view.Answered ? "It is still yours" : "Are you still using this computer?";
            count.Opacity = view.Answered ? 0.25 : 1;
            if (view.Answered)
            {
                // A shorter text must not move the buttons away from the mouse.
                text.MinHeight = Math.Max(text.MinHeight, text.ActualHeight);
                text.Text = "If you leave now, click “I’m done”. Then team jobs can run here.";
                return;
            }
            text.ClearValue(FrameworkElement.MinHeightProperty);
            count.Text = Words.Countdown(view.Left);
            text.Text = "Nobody has touched it for " + Words.Minutes(view.QuietFor) + ". When the time is up, it runs team jobs again" +
                (view.Person == null ? "" : ", and #beam-machine says that " + view.Person + " is off") + ". Your programs stay open, and you can take it back at any time.";
        }
    }
}
